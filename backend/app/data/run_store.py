"""core/runs/store.py — persistencia y ciclo de vida de ejecuciones (P59).

SQLite local (`runs.db` en la carpeta de datos) con migraciones: runs, tasks, events, checkpoints; cada escritura en una
transacción. Reglas:
  · Al arrancar, toda ejecución activa pasa a `interrupted` (nunca a `completed`): el estado tras un reinicio es
    desconocido y la interfaz lo muestra así; NO se reejecutan escrituras ni efectos externos automáticamente.
  · Cancelar = solicitar la parada (`cancel_requested`); quien ejecuta corta inferencia/procesos y registra los efectos
    ya realizados en el evento `run.cancelled`.
  · Un checkpoint se guarda REDACTADO (sin secretos ni razonamiento privado).
  · Retención limitada (por defecto 200 ejecuciones y 30 días); incógnito = no se persiste nada.
  · Aislamiento: las consultas por proyecto nunca devuelven ejecuciones de otro.
"""
from __future__ import annotations

import json
import secrets
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path

from app.data.db import open_db, table_storage_bytes
from app.data.run_events import TERMINALES, RunEvent, redact

ACTIVOS = ("running", "waiting_approval", "pending")
MAX_RUNS = 200
MAX_AGE_DAYS = 30


def _env_num(name: str, default: float) -> float:
    import os
    try:
        return float(os.environ.get(name, "").strip() or default)
    except ValueError:
        return default


def _recortar(v, n: int):
    """R11: los textos largos de un evento persistido (p. ej. `result_preview`, hasta 20 000 car.) se guardan recortados:
    el cuerpo completo ya salió por el flujo en vivo; runs.db solo necesita lo suficiente para inspeccionar. 0 = sin recorte."""
    if n <= 0:
        return v
    if isinstance(v, str):
        return v if len(v) <= n else v[:n] + "…"
    if isinstance(v, dict):
        return {k: _recortar(x, n) for k, x in v.items()}
    if isinstance(v, list):
        return [_recortar(x, n) for x in v]
    return v


def _m1(c: sqlite3.Connection) -> None:
    for sql in (   # sentencias sueltas: executescript haría COMMIT dentro de la transacción de la migración
        "CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY, project_id TEXT, kind TEXT, status TEXT NOT NULL, created REAL NOT NULL, "
        "updated REAL NOT NULL, cancel_requested INTEGER DEFAULT 0, attempt INTEGER DEFAULT 1, last_seq INTEGER DEFAULT 0, error TEXT)",
        "CREATE INDEX IF NOT EXISTS idx_runs_project ON runs(project_id)",
        "CREATE TABLE IF NOT EXISTS tasks (run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE, task_id TEXT NOT NULL, "
        "status TEXT, title TEXT, revision INTEGER DEFAULT 1, PRIMARY KEY (run_id, task_id))",
        "CREATE TABLE IF NOT EXISTS run_events (run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE, seq INTEGER NOT NULL, "
        "type TEXT NOT NULL, ts REAL NOT NULL, payload TEXT, PRIMARY KEY (run_id, seq))",
        "CREATE TABLE IF NOT EXISTS checkpoints (run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE, seq INTEGER NOT NULL, "
        "ts REAL NOT NULL, data TEXT NOT NULL, PRIMARY KEY (run_id, seq))"):
        c.execute(sql)


def _m2(c: sqlite3.Connection) -> None:
    """P70: inspecciones de autoridad efectiva; solo se AÑADEN (una por revisión de política/modelo/cuenta)."""
    c.execute("CREATE TABLE IF NOT EXISTS inspections (run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE, "
              "n INTEGER NOT NULL, ts REAL NOT NULL, revision TEXT, data TEXT NOT NULL, PRIMARY KEY (run_id, n))")


def _m3(c: sqlite3.Connection) -> None:
    """AND-103: solicitudes de aprobación DURABLES (sobreviven al reinicio). Una por (run, approval_id); el estado solo avanza."""
    c.execute("CREATE TABLE IF NOT EXISTS approvals (run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE, approval_id TEXT NOT NULL, "
              "tool TEXT NOT NULL, decision_path TEXT, args_hash TEXT NOT NULL, nonce TEXT NOT NULL, payload TEXT, created REAL NOT NULL, "
              "expires REAL NOT NULL, status TEXT NOT NULL, decided REAL, scope TEXT, note TEXT, PRIMARY KEY (run_id, approval_id))")


def _copy_legacy(conn: sqlite3.Connection, path: Path | None) -> None:
    """Importa tablas conocidas en una sola transacción, con el archivo de origen en solo lectura."""
    if path is None or not path.is_file():
        return
    tables = (
        ("runs", "runs", "id, project_id, kind, status, created, updated, cancel_requested, attempt, last_seq, error"),
        ("tasks", "tasks", "run_id, task_id, status, title, revision"),
        ("events", "run_events", "run_id, seq, type, ts, payload"),
        ("checkpoints", "checkpoints", "run_id, seq, ts, data"),
        ("inspections", "inspections", "run_id, n, ts, revision, data"),
        ("approvals", "approvals", "run_id, approval_id, tool, decision_path, args_hash, nonce, payload, created, expires, status, decided, scope, note"),
    )
    from app.data.db import open_read_only

    with closing(open_read_only(path)) as old:
        old.execute("BEGIN")
        present = {row[0] for row in old.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for source, target, columns in tables:
            if source not in present:
                continue
            marks = ", ".join("?" for _ in columns.split(","))
            rows = old.execute(f"SELECT {columns} FROM {source}")  # nosec B608 - columnas y tablas de la lista fija de arriba
            conn.executemany(f"INSERT INTO {target} ({columns}) VALUES ({marks})", rows)  # nosec B608


def _merge_events(conn: sqlite3.Connection, legacy: Path | None) -> None:
    # v1-v3 de RunStore usaban `events`; events.db usa ese nombre para las sesiones.
    cols = {row[1] for row in conn.execute("PRAGMA table_info(events)")}
    _m1(conn)
    if "run_id" in cols and "session_id" not in cols:
        conn.execute("INSERT INTO run_events SELECT run_id, seq, type, ts, payload FROM events")
        conn.execute("ALTER TABLE events RENAME TO legacy_run_events")
    _copy_legacy(conn, legacy)


APPROVAL_STATES = ("pending", "approved", "denied", "expired", "invalidated", "consumed")


class RunStore:
    PERSIST = {"run.started", "phase.changed", "task.updated", "tool.started", "tool.finished", "approval.required",
               "artifact.ready", "usage.updated", *TERMINALES}          # los message.delta no se guardan (solo el estado)

    def __init__(self, db_path: str | Path, *, max_runs: int = MAX_RUNS, max_age_days: int = MAX_AGE_DAYS, clock=time.time, legacy_path: Path | None = None):
        from app.data.migration_runner import Migration, run_migrations
        self.path, self.max_runs, self.max_age, self.clock = Path(db_path), max_runs, max_age_days, clock
        with closing(open_db(self.path)) as conn:
            if conn.execute("PRAGMA page_count").fetchone()[0] <= 1:
                conn.execute("PRAGMA auto_vacuum=INCREMENTAL")
        res = run_migrations(self.path, [Migration(1, "ejecuciones (P59)", _m1), Migration(2, "inspecciones (P70)", _m2),
                                       Migration(3, "aprobaciones durables (AND-103)", _m3),
                                       Migration(4, "unificación del registro", lambda conn: _merge_events(conn, legacy_path))], backup_root=self.path.parent / "backups")
        self.degraded = not res.ok
        self._lock = threading.RLock()
        self._c = open_db(self.path, check_same_thread=False)
        self._c.row_factory = sqlite3.Row

    def close(self) -> None:
        with self._lock:
            self._c.close()

    # ── ciclo de vida ────────────────────────────────────────────────────────────────────────────
    def recover_after_restart(self) -> int:
        """Activas → interrupted. Devuelve cuántas. AND-103: un run en espera de aprobación con solicitud VIGENTE (pendiente, o
        aprobada y aún sin consumir) NO se interrumpe: sigue en `waiting_approval` con su solicitud; las caducadas se cierran antes."""
        self.expire_due()
        with self._lock, self._c:
            n = self._c.execute(
                "UPDATE runs SET status='interrupted', updated=? WHERE status IN ('running','waiting_approval','pending') "
                "AND NOT (status='waiting_approval' AND EXISTS (SELECT 1 FROM approvals a WHERE a.run_id=runs.id "
                "AND a.status IN ('pending','approved')))", (self.clock(),)).rowcount
        return n

    def start(self, run_id: str, *, project_id: str | None, kind: str, incognito: bool = False) -> bool:
        if incognito or self.degraded:
            return False
        now = self.clock()
        with self._lock, self._c:
            self._c.execute("INSERT OR IGNORE INTO runs (id, project_id, kind, status, created, updated) VALUES (?,?,?,?,?,?)",
                            (run_id, project_id, kind, "running", now, now))
        self.enforce_retention()
        return True

    def record(self, ev: RunEvent, *, incognito: bool = False) -> None:
        if incognito or self.degraded or ev.type not in self.PERSIST:
            return
        estado = {"run.completed": "completed", "run.failed": "failed", "run.cancelled": "cancelled",
                  "approval.required": "waiting_approval"}.get(ev.type)
        with self._lock, self._c:
            fila = self._c.execute("SELECT status FROM runs WHERE id=?", (ev.run_id,)).fetchone()
            if fila is None:
                return
            if fila["status"] in ("completed", "failed", "cancelled") and ev.type not in TERMINALES:
                return                                    # un terminal no vuelve a running
            self._c.execute("INSERT OR IGNORE INTO run_events (run_id, seq, type, ts, payload) VALUES (?,?,?,?,?)",
                            (ev.run_id, ev.seq, ev.type, ev.timestamp, json.dumps(_recortar(redact(ev.payload), int(_env_num("ANDROMEDA_RUNS_MAX_TEXT", 2000))), ensure_ascii=False)))
            if ev.type == "task.updated":
                p = ev.payload
                self._c.execute("INSERT INTO tasks (run_id, task_id, status, title, revision) VALUES (?,?,?,?,?) "
                                "ON CONFLICT(run_id, task_id) DO UPDATE SET status=excluded.status, "
                                "title=COALESCE(excluded.title, tasks.title), revision=tasks.revision+1",
                                (ev.run_id, p["task_id"], p["status"], p.get("title"), int(p.get("revision") or 1)))
            self._c.execute("UPDATE runs SET last_seq=MAX(last_seq, ?), updated=?, status=COALESCE(?, CASE WHEN status='waiting_approval' "
                            "AND ?='tool.started' THEN 'running' ELSE status END), error=COALESCE(?, error) WHERE id=?",
                            (ev.seq, self.clock(), estado, ev.type, ev.payload.get("code") if ev.type == "run.failed" else None,
                             ev.run_id))

    def request_cancel(self, run_id: str) -> bool:
        with self._lock, self._c:
            return bool(self._c.execute("UPDATE runs SET cancel_requested=1, updated=? WHERE id=? AND status IN ('running','waiting_approval','pending')",
                                        (self.clock(), run_id)).rowcount)

    def cancel_requested(self, run_id: str) -> bool:
        with self._lock:
            r = self._c.execute("SELECT cancel_requested FROM runs WHERE id=?", (run_id,)).fetchone()
        return bool(r and r[0])

    def checkpoint(self, run_id: str, seq: int, data: dict, *, incognito: bool = False) -> None:
        if incognito or self.degraded:
            return
        with self._lock, self._c:
            self._c.execute("INSERT OR REPLACE INTO checkpoints (run_id, seq, ts, data) VALUES (?,?,?,?)",
                            (run_id, seq, self.clock(), json.dumps(redact(data), ensure_ascii=False)))

    def note_effect(self, run_id: str, tool: str, fp: str, *, incognito: bool = False) -> None:
        """AND-103: anota en el checkpoint del run una herramienta con efecto YA aplicada (nombre + huella de args, nunca los args), para
        que la reanudación no la repita. Conserva el resto del checkpoint. Run desconocido: no hace nada."""
        if incognito or self.degraded:
            return
        with self._lock, self._c:
            if self._c.execute("SELECT 1 FROM runs WHERE id=?", (run_id,)).fetchone() is None:
                return
            prev = self.last_checkpoint(run_id) or {}
            done = [d for d in (prev.get("effects_done") or []) if isinstance(d, dict)][-199:]
            done.append({"tool": str(tool)[:80], "fp": str(fp)[:16]})
            nxt = self._c.execute("SELECT COALESCE(MAX(seq),0)+1 FROM checkpoints WHERE run_id=?", (run_id,)).fetchone()[0]
            self._c.execute("INSERT OR REPLACE INTO checkpoints (run_id, seq, ts, data) VALUES (?,?,?,?)",
                            (run_id, nxt, self.clock(), json.dumps(redact({**prev, "effects_done": done}), ensure_ascii=False)))

    def annotate_checkpoint(self, run_id: str, extra: dict, *, incognito: bool = False) -> bool:
        """PMN-013/015: añade claves (redactadas) al último checkpoint sin perder el resto (spec de reanudación, efectos). Run desconocido: no hace nada."""
        if incognito or self.degraded:
            return False
        with self._lock, self._c:
            if self._c.execute("SELECT 1 FROM runs WHERE id=?", (run_id,)).fetchone() is None:
                return False
            prev = self.last_checkpoint(run_id) or {}
            nxt = self._c.execute("SELECT COALESCE(MAX(seq),0)+1 FROM checkpoints WHERE run_id=?", (run_id,)).fetchone()[0]
            self._c.execute("INSERT OR REPLACE INTO checkpoints (run_id, seq, ts, data) VALUES (?,?,?,?)",
                            (run_id, nxt, self.clock(), json.dumps(redact({**prev, **extra}), ensure_ascii=False)))
        return True

    def note_context(self, run_id: str, meta: dict, *, incognito: bool = False) -> bool:
        """PMN-013: el run guarda el hash del snapshot de contexto con el que ARRANCÓ (evento `phase.changed` + checkpoint). Solo huellas."""
        if incognito or self.degraded:
            return False
        slim = {k: meta.get(k) for k in ("hash", "security_fingerprint", "project_revision", "contract_version") if meta.get(k) is not None}
        with self._lock, self._c:
            r = self._c.execute("SELECT status, last_seq FROM runs WHERE id=?", (run_id,)).fetchone()
            if r is None or r["status"] in ("completed", "failed", "cancelled"):
                return False
            seq = int(r["last_seq"] or 0) + 1
            self._c.execute("INSERT OR IGNORE INTO run_events (run_id, seq, type, ts, payload) VALUES (?,?,?,?,?)",
                            (run_id, seq, "phase.changed", self.clock(),
                             json.dumps({"phase": "context_snapshot", "detail": f"{slim.get('hash')}|{slim.get('security_fingerprint')}"})))
            self._c.execute("UPDATE runs SET last_seq=?, updated=? WHERE id=?", (seq, self.clock(), run_id))
        return self.annotate_checkpoint(run_id, {"context_snapshot": slim})

    def invalidate_approvals(self, run_id: str, reason: str = "") -> int:
        """PMN-013: un cambio de seguridad invalida las aprobaciones aún sin consumir del run (pendientes o aprobadas): la siguiente acción
        vuelve a pedirse con la política vigente. No cierra el run. Devuelve cuántas."""
        with self._lock, self._c:
            n = self._c.execute("UPDATE approvals SET status='invalidated', decided=COALESCE(decided,?), note=? WHERE run_id=? AND status IN ('pending','approved')",
                                (self.clock(), redact(reason)[:300], run_id)).rowcount
        return n

    # ── consultas ────────────────────────────────────────────────────────────────────────────────
    def get(self, run_id: str, project_id: str | None = None) -> dict | None:
        with self._lock:
            r = self._c.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        if r is None or (project_id is not None and r["project_id"] != project_id):
            return None
        return dict(r)

    def list(self, project_id: str | None = None, limit: int = 50) -> list[dict]:
        with self._lock:
            if project_id is None:
                rows = self._c.execute("SELECT * FROM runs ORDER BY updated DESC LIMIT ?", (limit,)).fetchall()
            else:
                rows = self._c.execute("SELECT * FROM runs WHERE project_id=? ORDER BY updated DESC LIMIT ?", (project_id, limit)).fetchall()
        return [dict(r) for r in rows]

    def events(self, run_id: str, after: int = 0) -> list[dict]:
        with self._lock:
            rows = self._c.execute("SELECT * FROM run_events WHERE run_id=? AND seq>? ORDER BY seq", (run_id, after)).fetchall()
        return [{"run_id": r["run_id"], "seq": r["seq"], "type": r["type"], "timestamp": r["ts"],
                 "payload": json.loads(r["payload"] or "{}")} for r in rows]

    def last_checkpoint(self, run_id: str) -> dict | None:
        with self._lock:
            r = self._c.execute("SELECT data FROM checkpoints WHERE run_id=? ORDER BY seq DESC LIMIT 1", (run_id,)).fetchone()
        return json.loads(r[0]) if r else None

    # ── AND-103: pausa durable por aprobación ────────────────────────────────────────────────────
    def _close_run(self, run_id: str, status: str, error: str, code: str) -> None:
        """Cierra el run con estado EXPLÍCITO (`error` = approval_expired | approval_denied | approval_invalid). Ya terminal: no toca."""
        r = self._c.execute("SELECT status, last_seq FROM runs WHERE id=?", (run_id,)).fetchone()
        if r is None or r["status"] in ("completed", "failed", "cancelled"):
            return
        seq = int(r["last_seq"] or 0) + 1
        tipo = "run.cancelled" if status == "cancelled" else "run.failed"
        payload = {"by": "approval"} if status == "cancelled" else {"code": code, "message": error, "retryable": False}
        self._c.execute("INSERT OR IGNORE INTO run_events (run_id, seq, type, ts, payload) VALUES (?,?,?,?,?)",
                        (run_id, seq, tipo, self.clock(), json.dumps(payload)))
        self._c.execute("UPDATE runs SET status=?, error=?, last_seq=?, updated=? WHERE id=?", (status, error, seq, self.clock(), run_id))

    @staticmethod
    def _ap(r) -> dict:
        d = dict(r)
        d["payload"] = json.loads(d.get("payload") or "{}")
        return d

    def request_approval(self, run_id: str, approval_id: str, *, tool: str, args_hash: str, ttl: float, decision_path: str = "",
                         payload: dict | None = None, project_id: str | None = None, kind: str = "agent",
                         incognito: bool = False) -> dict | None:
        """Persiste la solicitud (herramienta, ruta de decisión, hash de argumentos, caducidad, nonce de un solo uso) y deja el run en
        `waiting_approval` con un checkpoint. Idempotente: repetirla con la misma acción pendiente (o ya aprobada y sin consumir)
        devuelve la MISMA fila. Una acción ya resuelta (consumida/denegada/caducada) o con otro hash abre una solicitud NUEVA (nonce
        nuevo): una aprobación vieja nunca vale para una repetición. None = no persistido (incógnito/degradado)."""
        if incognito or self.degraded:
            return None
        now = self.clock()
        with self._lock, self._c:
            self._c.execute("INSERT OR IGNORE INTO runs (id, project_id, kind, status, created, updated) VALUES (?,?,?,?,?,?)",
                            (run_id, project_id, kind, "running", now, now))
            r = self._c.execute("SELECT * FROM approvals WHERE run_id=? AND approval_id=?", (run_id, approval_id)).fetchone()
            vigente = r is not None and r["args_hash"] == args_hash and r["expires"] > now and r["status"] in ("pending", "approved")
            if not vigente:
                self._c.execute("INSERT OR REPLACE INTO approvals (run_id, approval_id, tool, decision_path, args_hash, nonce, payload, "
                                "created, expires, status) VALUES (?,?,?,?,?,?,?,?,?,'pending')",
                                (run_id, approval_id, tool, decision_path[:300], args_hash, secrets.token_hex(8),
                                 json.dumps(redact(payload or {}), ensure_ascii=False), now, now + max(1.0, float(ttl))))
                prev = self.last_checkpoint(run_id) or {}
                nxt = (self._c.execute("SELECT COALESCE(MAX(seq),0)+1 FROM checkpoints WHERE run_id=?", (run_id,)).fetchone()[0])
                self._c.execute("INSERT OR REPLACE INTO checkpoints (run_id, seq, ts, data) VALUES (?,?,?,?)",
                                (run_id, nxt, now, json.dumps(redact({**prev, "approval_wait": {"approval_id": approval_id, "tool": tool,
                                                                                               "args_hash": args_hash}}), ensure_ascii=False)))
            self._c.execute("UPDATE runs SET status='waiting_approval', updated=? WHERE id=? AND status IN ('running','pending','interrupted','waiting_approval')",
                            (now, run_id))
            return self._ap(self._c.execute("SELECT * FROM approvals WHERE run_id=? AND approval_id=?", (run_id, approval_id)).fetchone())

    def get_approval(self, run_id: str, approval_id: str) -> dict | None:
        with self._lock:
            r = self._c.execute("SELECT * FROM approvals WHERE run_id=? AND approval_id=?", (run_id, approval_id)).fetchone()
        return self._ap(r) if r else None

    def pending_approvals(self, run_id: str | None = None) -> list[dict]:
        """Solicitudes aún por decidir y vigentes (las caducadas se cierran aquí)."""
        self.expire_due()
        with self._lock:
            q, a = "SELECT * FROM approvals WHERE status='pending'", ()
            if run_id is not None:
                q, a = q + " AND run_id=?", (run_id,)
            rows = self._c.execute(q + " ORDER BY created", a).fetchall()
        return [self._ap(r) for r in rows]

    def expire_due(self) -> list[tuple[str, str]]:
        """Caduca las solicitudes vencidas. Solo una solicitud PENDIENTE (nadie decidió) cierra su run en `waiting_approval`
        (`failed`, error `approval_expired`) y solo si no le queda otra vigente: un run vivo, ya terminado o ya aprobado nunca
        se marca fallido por una aprobación sin consumir. Devuelve [(run, approval)]."""
        now = self.clock()
        with self._lock, self._c:
            rows = self._c.execute("SELECT run_id, approval_id, status FROM approvals WHERE status IN ('pending','approved') AND expires<=?", (now,)).fetchall()
            for rid, aid, st in rows:
                self._c.execute("UPDATE approvals SET status='expired', decided=COALESCE(decided,?) WHERE run_id=? AND approval_id=?", (now, rid, aid))
                if st == "pending" and self._c.execute("SELECT 1 FROM runs WHERE id=? AND status='waiting_approval'", (rid,)).fetchone() \
                        and not self._c.execute("SELECT 1 FROM approvals WHERE run_id=? AND status IN ('pending','approved') AND expires>?", (rid, now)).fetchone():
                    self._close_run(rid, "failed", "approval_expired", "timeout")
        return [(r[0], r[1]) for r in rows]

    def expire_approval(self, run_id: str, approval_id: str, *, close_run: bool = False) -> bool:
        """Caducidad observada por quien esperaba en vivo (el bucle recibe «denegado» y decide); `close_run` cierra el run."""
        with self._lock, self._c:
            n = self._c.execute("UPDATE approvals SET status='expired', decided=? WHERE run_id=? AND approval_id=? AND status='pending'",
                                (self.clock(), run_id, approval_id)).rowcount
            if n and close_run:
                self._close_run(run_id, "failed", "approval_expired", "timeout")
        return bool(n)

    def decide_approval(self, run_id: str, approval_id: str, allow: bool, *, args_hash: str | None = None, scope: str = "once",
                        note: str = "", close_on_deny: bool = False) -> dict:
        """Registra la decisión de forma ATÓMICA. state: approved | denied | duplicate (ya decidida: la primera gana, no se ejecuta dos
        veces) | expired | mismatch (el hash que vio la persona no es el de la solicitud: se invalida y se cierra el run) | invalidated | unknown.
        `close_on_deny`: sin nadie esperando en vivo (tras reiniciar) un rechazo cierra el run (`cancelled`, error `approval_denied`)."""
        now = self.clock()
        with self._lock, self._c:
            r = self._c.execute("SELECT * FROM approvals WHERE run_id=? AND approval_id=?", (run_id, approval_id)).fetchone()
            if r is None:
                return {"ok": False, "state": "unknown", "allow": None}
            st = r["status"]
            if st in ("approved", "denied", "consumed"):
                return {"ok": True, "state": "duplicate", "allow": st != "denied"}
            if st in ("expired", "invalidated"):
                return {"ok": False, "state": st, "allow": None}
            if r["expires"] <= now:
                self._c.execute("UPDATE approvals SET status='expired', decided=? WHERE run_id=? AND approval_id=?", (now, run_id, approval_id))
                self._close_run(run_id, "failed", "approval_expired", "timeout")
                return {"ok": False, "state": "expired", "allow": None}
            if args_hash is not None and args_hash != r["args_hash"]:
                self._c.execute("UPDATE approvals SET status='invalidated', decided=? WHERE run_id=? AND approval_id=?", (now, run_id, approval_id))
                self._close_run(run_id, "failed", "approval_invalid", "permission_denied")
                return {"ok": False, "state": "mismatch", "allow": None}
            nuevo = "approved" if allow else "denied"
            self._c.execute("UPDATE approvals SET status=?, decided=?, scope=?, note=? WHERE run_id=? AND approval_id=?",
                            (nuevo, now, "session" if scope == "session" else "once", redact(note)[:300], run_id, approval_id))
            if not allow and close_on_deny:
                self._close_run(run_id, "cancelled", "approval_denied", "permission_denied")
            return {"ok": True, "state": nuevo, "allow": bool(allow)}

    def claim_approved(self, run_id: str, approval_id: str, args_hash: str) -> dict:
        """Consume la aprobación UNA sola vez, solo para la acción exacta (hash) y sin caducar. {ok, reason, approval}. reason:
        consumed | expired | mismatch | not_approved | unknown. Al consumir, el run vuelve a `running`."""
        now = self.clock()
        with self._lock, self._c:
            r = self._c.execute("SELECT * FROM approvals WHERE run_id=? AND approval_id=?", (run_id, approval_id)).fetchone()
            if r is None:
                return {"ok": False, "reason": "unknown", "approval": None}
            if r["status"] == "consumed":
                return {"ok": False, "reason": "consumed", "approval": None}
            if r["status"] != "approved":
                return {"ok": False, "reason": "expired" if r["status"] == "expired" else "not_approved", "approval": None}
            if r["expires"] <= now:
                self._c.execute("UPDATE approvals SET status='expired' WHERE run_id=? AND approval_id=?", (run_id, approval_id))
                self._close_run(run_id, "failed", "approval_expired", "timeout")
                return {"ok": False, "reason": "expired", "approval": None}
            if r["args_hash"] != args_hash:
                return {"ok": False, "reason": "mismatch", "approval": None}      # no consume: la aprobación sigue valiendo para SU acción
            self._c.execute("UPDATE approvals SET status='consumed' WHERE run_id=? AND approval_id=? AND status='approved'", (run_id, approval_id))
            self._c.execute("UPDATE runs SET status='running', updated=? WHERE id=? AND status='waiting_approval'", (now, run_id))
            return {"ok": True, "reason": "consumed", "approval": self._ap({**dict(r), "status": "consumed"})}

    def cancel_run(self, run_id: str, reason: str) -> bool:
        """AND-103: no se puede reanudar con seguridad → el run pasa a `cancelled` con motivo explícito y sus solicitudes sin consumir
        se invalidan (nunca se ejecuta a ciegas). Un run ya terminal no se toca."""
        now = self.clock()
        with self._lock, self._c:
            self._c.execute("UPDATE approvals SET status='invalidated', decided=COALESCE(decided,?) WHERE run_id=? AND status IN ('pending','approved')",
                            (now, run_id))
            r = self._c.execute("SELECT status FROM runs WHERE id=?", (run_id,)).fetchone()
            if r is None or r["status"] in ("completed", "failed", "cancelled"):
                return False
            self._close_run(run_id, "cancelled", reason[:60], "permission_denied")
        return True

    def finish_run(self, run_id: str, status: str, error: str = "") -> bool:
        """Estado terminal de un run (completed | failed | cancelled) al acabar su trabajo; invalida sus solicitudes sin consumir
        (una aprobación vieja no vale tras terminar). Ya terminal o desconocido (p. ej. incógnito): no toca y devuelve False."""
        if status not in ("completed", "failed", "cancelled"):
            return False
        now = self.clock()
        with self._lock, self._c:
            self._c.execute("UPDATE approvals SET status='invalidated', decided=COALESCE(decided,?) WHERE run_id=? AND status IN ('pending','approved')",
                            (now, run_id))
            r = self._c.execute("SELECT status, last_seq FROM runs WHERE id=?", (run_id,)).fetchone()
            if r is None or r["status"] in ("completed", "failed", "cancelled"):
                return False
            seq = int(r["last_seq"] or 0) + 1
            tipo = {"completed": "run.completed", "failed": "run.failed", "cancelled": "run.cancelled"}[status]
            payload = {} if status == "completed" else ({"by": "job"} if status == "cancelled" else
                                                        {"code": "internal", "message": error, "retryable": False})
            self._c.execute("INSERT OR IGNORE INTO run_events (run_id, seq, type, ts, payload) VALUES (?,?,?,?,?)",
                            (run_id, seq, tipo, now, json.dumps(payload)))
            self._c.execute("UPDATE runs SET status=?, error=?, last_seq=?, updated=? WHERE id=?",
                            (status, error or None if status != "completed" else None, seq, now, run_id))
        return True

    def waiting_counts(self) -> dict[str, int]:
        """AND-103: run → nº de solicitudes vigentes (pendientes, o aprobadas sin consumir) de runs en `waiting_approval`."""
        self.expire_due()
        with self._lock:
            rows = self._c.execute("SELECT a.run_id, COUNT(*) FROM approvals a JOIN runs r ON r.id=a.run_id WHERE r.status='waiting_approval' "
                                   "AND a.status IN ('pending','approved') GROUP BY a.run_id").fetchall()
        return {r[0]: int(r[1]) for r in rows}

    def resume_state(self, run_id: str) -> dict | None:
        """Qué hace falta para reanudar: último checkpoint + aprobaciones aprobadas sin consumir (con SU payload original)."""
        run = self.get(run_id)
        if run is None:
            return None
        with self._lock:
            rows = self._c.execute("SELECT * FROM approvals WHERE run_id=? AND status='approved' AND expires>? ORDER BY created",
                                   (run_id, self.clock())).fetchall()
        return {"status": run["status"], "error": run["error"], "checkpoint": self.last_checkpoint(run_id),
                "approved": [self._ap(r) for r in rows]}

    # ── P70: inspecciones ────────────────────────────────────────────────────────────────────────
    @staticmethod
    def _clave(d: dict) -> str:
        return json.dumps([d.get("policy_revision"), d.get("model"), d.get("account_ref"),
                           {k: v.get("estado") for k, v in (d.get("capabilities") or {}).items()},
                           (d.get("sandbox") or {}).get("estado")], sort_keys=True)

    def add_inspection(self, run_id: str, dto: dict, *, incognito: bool = False) -> bool:
        """Añade la inspección si cambió algo respecto a la última. Las anteriores nunca se reescriben."""
        if incognito or self.degraded:
            return False
        with self._lock, self._c:
            if self._c.execute("SELECT 1 FROM runs WHERE id=?", (run_id,)).fetchone() is None:
                return False
            ult = self._c.execute("SELECT n, data FROM inspections WHERE run_id=? ORDER BY n DESC LIMIT 1", (run_id,)).fetchone()
            if ult and self._clave(json.loads(ult["data"])) == self._clave(dto):
                return False
            self._c.execute("INSERT INTO inspections (run_id, n, ts, revision, data) VALUES (?,?,?,?,?)",
                            (run_id, (ult["n"] + 1) if ult else 1, self.clock(), dto.get("policy_revision"),
                             json.dumps(redact(dto), ensure_ascii=False)))
        return True

    def inspections(self, run_id: str) -> list[dict]:
        with self._lock:
            filas = self._c.execute("SELECT data FROM inspections WHERE run_id=? ORDER BY n", (run_id,)).fetchall()
        return [json.loads(f[0]) for f in filas]

    def enforce_retention(self) -> int:
        limite = self.clock() - self.max_age * 86400
        with self._lock, self._c:
            n = self._c.execute("DELETE FROM runs WHERE updated < ? AND status NOT IN ('running','waiting_approval')", (limite,)).rowcount
            sobran = self._c.execute("SELECT id FROM runs WHERE status NOT IN ('running','waiting_approval') ORDER BY updated DESC "
                                     "LIMIT -1 OFFSET ?", (self.max_runs,)).fetchall()
            for (rid,) in sobran:
                self._c.execute("DELETE FROM runs WHERE id=?", (rid,))
            n += len(sobran) + self._enforce_size()
        return n

    def _enforce_size(self) -> int:
        """R11: tope de tamaño (ANDROMEDA_RUNS_MAX_MB, 256; 0 = sin tope): si runs.db lo supera se borran los runs terminados más
        antiguos (de 10 en 10) hasta bajar; las páginas libres se devuelven con incremental_vacuum (efectivo en bases nuevas)."""
        tope = _env_num("ANDROMEDA_RUNS_MAX_MB", 256) * 1048576
        borrados = 0
        try:
            while tope > 0:
                used = table_storage_bytes(self._c, ("runs", "run_events", "tasks", "checkpoints", "inspections", "approvals"))
                if used is None or used <= tope:
                    break
                ids = self._c.execute("SELECT id FROM runs WHERE status NOT IN ('running','waiting_approval') ORDER BY updated LIMIT 10").fetchall()
                if not ids:
                    break
                for (rid,) in ids:
                    self._c.execute("DELETE FROM runs WHERE id=?", (rid,))
                borrados += len(ids)
                self._c.commit()
                self._c.execute("PRAGMA incremental_vacuum(5000)")
                self._c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except sqlite3.Error:
            pass
        return borrados
