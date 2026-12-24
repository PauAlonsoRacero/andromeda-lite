"""store.py — tabla `events` en SQLite.

Reglas:
  · `seq` crece de uno en uno por sesión y se asigna BAJO CERROJO, así que 1 000 eventos concurrentes no se desordenan.
  · Metadatos (rutas, URLs, nombres, tamaños) SIEMPRE. Cuerpos de prompts/respuestas/resultados SOLO con ANDROMEDA_DIAGNOSTICS=1.
  · Payload > ~10 000 caracteres → comprimido (zlib) y marcado en `enc`.
  · Incógnito = solo memoria: ni una fila en disco. Se purga junto con la conversación.
  · SQLite nunca bloquea el bucle async: `aappend` ejecuta en un hilo (`asyncio.to_thread`).
  · El registro contiene rutas y URLs = datos sensibles. No se exporta por defecto.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import queue
import threading
import time
import zlib
from pathlib import Path

from app.data.db import table_storage_bytes
from app.eventlog.types import EVENT_TYPES

COMPRESS_OVER = 10_000
_STOP_WRITER = object()
# Claves cuyo valor es un CUERPO (contenido de prompts, respuestas o resultados): se omiten salvo en diagnóstico.
BODY_KEYS = frozenset({"content", "prompt", "response", "text", "body", "result", "output", "messages", "stdout", "stderr"})

_SCHEMA = """
CREATE TABLE IF NOT EXISTS events(
  session_id TEXT NOT NULL, seq INTEGER NOT NULL, ts REAL NOT NULL, run_id TEXT, parent_seq INTEGER,
  type TEXT NOT NULL, payload_json BLOB NOT NULL, enc TEXT NOT NULL DEFAULT 'json', size INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY(session_id, seq));
CREATE INDEX IF NOT EXISTS idx_events_session ON events(session_id, seq);
-- PERF-ARCH: recent()/scan() ordenan por ts (panel de salud, skill_learning, workflows): sin índice, recorrido completo + ordenación.
CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts);
"""


def diagnostics_on() -> bool:
    return os.environ.get("ANDROMEDA_DIAGNOSTICS", "").strip().lower() in ("1", "true", "yes", "on")


def sanitize(payload: dict | None) -> dict:
    """Quita los cuerpos salvo con diagnóstico; deja `<clave>_chars` para saber que existían."""
    out: dict = {}
    for k, v in (payload or {}).items():
        if k in BODY_KEYS and not diagnostics_on():
            out[f"{k}_chars"] = len(v) if isinstance(v, (str, list, dict)) else 0
        else:
            out[k] = v
    return out


logger = logging.getLogger("andromeda.eventlog")


def _env_num(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, "").strip() or default)
    except ValueError:
        return default


# R11: retención de events.db. Configurable por entorno; 0 desactiva el límite correspondiente.
RETENTION_DAYS_DEFAULT = 30.0
MAX_MB_DEFAULT = 512.0
RETENTION_CHECK_EVERY_S = 600.0        # purga barata: como mucho una vez cada 10 min (y solo si hay escrituras)


class EventLog:
    def __init__(self, path: Path | str | None) -> None:
        self.path = Path(path) if path else None
        self._lock = threading.RLock()
        self._q: queue.Queue = queue.Queue()
        self._worker_lock = threading.Lock()
        self._worker: threading.Thread | None = None
        self._mem: dict[str, list[dict]] = {}            # incógnito
        self._seq: dict[str, int] = {}
        self._w = None                                   # R7: conexión de escritura persistente (siempre bajo self._lock)
        self._last_retention = time.monotonic()
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            c = self._conn()
            try:
                if not self.path.exists() or self.path.stat().st_size == 0:
                    c.execute("PRAGMA auto_vacuum=INCREMENTAL")      # solo surte efecto en una base nueva
                c.executescript(_SCHEMA)
                c.commit()
            finally:
                c.close()
            import atexit
            atexit.register(self.close)

    def _conn(self):
        from app.core.db import open_db
        return open_db(self.path)

    def _wconn(self):
        """Conexión persistente de escritura (R7: 0,87 ms → ~0,01 ms por evento). Llamar SOLO con self._lock tomado."""
        if self._w is None:
            from app.core.db import open_db
            self._w = open_db(self.path, check_same_thread=False)
        return self._w

    def close(self) -> None:
        """Cierre limpio (apagado): vuelca la cola, hace checkpoint del WAL y cierra la conexión persistente."""
        with self._worker_lock:
            if self._worker is not None:
                self._q.put(_STOP_WRITER)
                self._worker.join()
                self._worker = None
        with self._lock:
            c, self._w = self._w, None
            if c is not None:
                try:
                    c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                except Exception:                         # noqa: BLE001
                    pass
                c.close()

    def enforce_retention(self, now: float | None = None) -> int:
        """R11: borra eventos más viejos que ANDROMEDA_EVENTLOG_RETENTION_DAYS (30) y, si el fichero supera
        ANDROMEDA_EVENTLOG_MAX_MB (512), el 20 % más antiguo; después recupera páginas (incremental_vacuum). Devuelve filas borradas."""
        if not self.path:
            return 0
        dias, tope = _env_num("ANDROMEDA_EVENTLOG_RETENTION_DAYS", RETENTION_DAYS_DEFAULT), _env_num("ANDROMEDA_EVENTLOG_MAX_MB", MAX_MB_DEFAULT)
        n = 0
        with self._lock:
            c = self._wconn()
            if dias > 0:
                n += c.execute("DELETE FROM events WHERE ts < ?", ((time.time() if now is None else now) - dias * 86400,)).rowcount
            used = table_storage_bytes(c, ("events",)) if tope > 0 else None
            if used is not None and used > tope * 1048576:
                total = c.execute("SELECT COUNT(*) FROM events").fetchone()[0]
                if total:
                    corte = c.execute("SELECT ts FROM events ORDER BY ts LIMIT 1 OFFSET ?", (max(0, total // 5),)).fetchone()
                    if corte:
                        n += c.execute("DELETE FROM events WHERE ts <= ?", (corte[0],)).rowcount
            c.commit()
            if n:
                c.execute("PRAGMA incremental_vacuum(2000)")
                c.execute("PRAGMA wal_checkpoint(PASSIVE)")
        return n

    # ── escritura ────────────────────────────────────────────────────────────
    def append(self, session_id: str, type_: str, payload: dict | None = None, *, run_id: str | None = None,
               parent_seq: int | None = None, incognito: bool = False) -> int:
        if type_ not in EVENT_TYPES:
            raise ValueError(f"tipo de evento desconocido: {type_}")
        data = sanitize(payload)
        raw = json.dumps(data, ensure_ascii=False, default=str)
        with self._lock:
            ts = time.time()                                    # dentro del cerrojo: ts no decrece al crecer seq
            if incognito or not self.path:
                seq = self._seq.get(session_id, 0) + 1
                self._seq[session_id] = seq
                self._mem.setdefault(session_id, []).append(
                    {"seq": seq, "ts": ts, "run_id": run_id, "parent_seq": parent_seq, "type": type_, "payload": data, "size": len(raw)})
                return seq
            enc, blob = "json", raw.encode("utf-8")
            if len(raw) > COMPRESS_OVER:
                enc, blob = "zlib", zlib.compress(blob, 6)
            c = self._wconn()
            try:
                row = c.execute("SELECT COALESCE(MAX(seq),0)+1 FROM events WHERE session_id=?", (session_id,)).fetchone()
                seq = int(row[0])
                c.execute("INSERT INTO events(session_id,seq,ts,run_id,parent_seq,type,payload_json,enc,size) VALUES(?,?,?,?,?,?,?,?,?)",
                          (session_id, seq, ts, run_id, parent_seq, type_, blob, enc, len(raw)))
                c.commit()
            except Exception:
                c.rollback()
                raise
            if time.monotonic() - self._last_retention > RETENTION_CHECK_EVERY_S:
                self._last_retention = time.monotonic()
                try:
                    self.enforce_retention(ts)
                except Exception:                                # noqa: BLE001 — la retención nunca tumba un registro
                    logger.debug("retención de events.db falló", exc_info=True)
            return seq

    async def aappend(self, *a, **k) -> int:
        return await asyncio.to_thread(self.append, *a, **k)

    def submit(self, *a, **k) -> None:
        """Encola un evento y vuelve al instante (para código síncrono dentro del bucle async). Un único hilo escribe, en orden."""
        with self._worker_lock:
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(target=self._drain, name="eventlog-writer", daemon=True)
                self._worker.start()
            self._q.put((a, k))

    def _drain(self) -> None:
        while True:
            item = self._q.get()
            try:
                if item is _STOP_WRITER:
                    return
                args, kwargs = item
                self.append(*args, **kwargs)
            except Exception:                                   # noqa: BLE001 — registrar nunca puede tumbar una tarea
                logger.exception("no se pudo registrar el evento")
            finally:
                self._q.task_done()

    def flush(self) -> None:
        self._q.join()

    # ── lectura ──────────────────────────────────────────────────────────────
    @staticmethod
    def _row(r: tuple) -> dict:
        seq, ts, run_id, parent, typ, blob, enc, size = r
        raw = zlib.decompress(blob).decode("utf-8") if enc == "zlib" else (blob.decode("utf-8") if isinstance(blob, bytes) else blob)
        return {"seq": seq, "ts": ts, "run_id": run_id, "parent_seq": parent, "type": typ, "payload": json.loads(raw), "size": size}

    def events(self, session_id: str, upto: int | None = None, *, after: int = 0, limit: int = 5000) -> list[dict]:
        with self._lock:
            mem = list(self._mem.get(session_id, ()))
        if mem:
            return [e for e in mem if e["seq"] > after and (upto is None or e["seq"] <= upto)][:limit]
        if not self.path:
            return []
        c = self._conn()
        try:
            q = ("SELECT seq,ts,run_id,parent_seq,type,payload_json,enc,size FROM events WHERE session_id=? AND seq>? "  # nosec B608 — fragmentos fijos; session_id/seq/limit van como parámetros
                 + ("AND seq<=? " if upto is not None else "") + "ORDER BY seq LIMIT ?")
            args = (session_id, after, *((upto,) if upto is not None else ()), limit)
            return [self._row(r) for r in c.execute(q, args).fetchall()]
        finally:
            c.close()

    def recent(self, limit: int = 5000) -> list[dict]:
        """Últimos eventos de TODAS las sesiones guardadas (el incógnito vive solo en memoria y no entra). Para el panel de salud."""
        if not self.path:
            return []
        c = self._conn()
        try:
            rows = c.execute("SELECT seq,ts,run_id,parent_seq,type,payload_json,enc,size FROM events ORDER BY ts DESC LIMIT ?",
                             (max(1, min(int(limit), 20000)),)).fetchall()
            return [self._row(r) for r in reversed(rows)]
        finally:
            c.close()

    def scan(self, types: tuple[str, ...] | None = None, limit: int = 20000) -> list[dict]:
        """NEW-25: últimos eventos guardados (de los tipos pedidos) CON su sesión, en orden. El incógnito no está en disco y no entra."""
        if not self.path:
            return []
        c = self._conn()
        try:
            filtro = (" WHERE type IN (" + ",".join("?" * len(types)) + ")") if types else ""
            rows = c.execute("SELECT session_id,seq,ts,run_id,parent_seq,type,payload_json,enc,size FROM events"  # nosec B608 — solo marcadores ?
                             + filtro + " ORDER BY ts DESC LIMIT ?", (*(types or ()), max(1, min(int(limit), 100000)))).fetchall()
            return [{"session_id": r[0], **self._row(r[1:])} for r in reversed(rows)]
        finally:
            c.close()

    def purge(self, session_id: str) -> int:
        with self._lock:
            n = len(self._mem.pop(session_id, ()))
            self._seq.pop(session_id, None)
        if self.path:
            with self._lock:
                c = self._wconn()
                n += c.execute("DELETE FROM events WHERE session_id=?", (session_id,)).rowcount
                c.commit()
        return n

    def purge_all(self) -> None:
        with self._lock:
            self._mem.clear()
            self._seq.clear()
        if self.path:
            with self._lock:
                c = self._wconn()
                c.execute("DELETE FROM events")
                c.commit()

    # ── reproducción: estado de la sesión en `seq = n` ──────────────────────────
    def replay(self, session_id: str, upto: int | None = None) -> dict:
        return replay(self.events(session_id, upto))


def replay(events: list[dict]) -> dict:
    """Estado derivado SOLO de los eventos (sin contadores aparte): lo que mostrarán Progreso, Salidas y «Usado»."""
    st: dict = {"seq": 0, "todo": [], "outputs": [], "files_read": [], "files_written": [], "web_searches": [], "web_fetched": [],
                "memory": [], "skills": [], "approvals": 0, "denied": 0, "compactions": 0, "tools": {}, "llm_calls": 0,
                "unverified": [], "state": None}

    def add(key, val):
        if val and val not in st[key]:
            st[key].append(val)

    for e in events:
        p, t = e["payload"], e["type"]
        st["seq"] = e["seq"]
        if t == "todo_update":
            st["todo"] = p.get("steps") or []
        elif t == "file_read":
            add("files_read", p.get("path"))
        elif t == "file_write":
            add("files_written", p.get("path"))
        elif t == "web_search":
            add("web_searches", p.get("query"))
        elif t == "web_fetch":
            add("web_fetched", p.get("url"))
        elif t == "memory_inject":
            add("memory", p.get("id") or p.get("title"))
        elif t in ("skill_load", "skill_run"):
            add("skills", p.get("name"))
        elif t == "output_created":
            st["outputs"].append({k: p.get(k) for k in ("name", "path", "kind", "size", "step") if k in p})
        elif t == "approval":
            st["approvals"] += 1
        elif t == "policy_denied":
            st["denied"] += 1
        elif t == "compaction":
            st["compactions"] += 1
        elif t == "tool_call_finished":
            n = p.get("name") or "?"
            st["tools"][n] = st["tools"].get(n, 0) + 1
        elif t == "llm_call":
            st["llm_calls"] += 1
        elif t == "claim_unverified":
            st["unverified"].append(p.get("claim"))
        elif t == "state_change" and not str(p.get("state") or "").startswith("subagent_"):      # las trazas del subagente (ECO-07) no son el estado de la ejecución
            st["state"] = p.get("state")
    return st


_LOGS: dict[str, EventLog] = {}
_LOGS_LOCK = threading.Lock()                # dos hilos no deben crear dos EventLog (y dos cerrojos) para la misma ruta


def get_eventlog(data_dir: Path | str) -> EventLog:
    path = Path(data_dir).resolve()
    key = str(path)
    with _LOGS_LOCK:
        if key not in _LOGS:
            _LOGS[key] = EventLog(path / "events.db")
        return _LOGS[key]
