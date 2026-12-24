"""data/thread_data.py — lo que cuelga de un hilo de Andromeda Code además de sus mensajes: archivos fijados, hallazgos de las revisiones
y recibos de las comprobaciones. Todo va por conversación (`thread:<id>` para un hilo, el id de la conversación para la sesión
principal): lo de un hilo nunca aparece en otro. Comparte archivo con los hilos (`code_threads.db`). En incógnito nadie escribe aquí.
"""
from __future__ import annotations

import json
import threading
import time
import uuid
from pathlib import Path

from app.data.db import open_db

MAX_PINS = 20
MAX_FINDINGS = 200
MAX_CHECKS = 60
FINDING_STATES = ("open", "fixed", "dismissed")
CHECK_STATES = ("passed", "failed", "unknown")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS thread_files (conv TEXT NOT NULL, path TEXT NOT NULL, ts REAL NOT NULL, PRIMARY KEY(conv, path));
CREATE TABLE IF NOT EXISTS thread_findings (
  id TEXT PRIMARY KEY, conv TEXT NOT NULL, cp INTEGER, source TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'open', ts REAL NOT NULL, data TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_find_conv ON thread_findings(conv, ts);
CREATE TABLE IF NOT EXISTS thread_checks (
  id TEXT PRIMARY KEY, conv TEXT NOT NULL, cp INTEGER, name TEXT NOT NULL, state TEXT NOT NULL, ts REAL NOT NULL, data TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_check_conv ON thread_checks(conv, ts);
CREATE TABLE IF NOT EXISTS thread_settings (k TEXT PRIMARY KEY, v TEXT NOT NULL);
"""


def conv_of(thread_id: str) -> str:
    return f"thread:{thread_id}"


class ThreadData:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._db = open_db(self.path, check_same_thread=False)
        self._db.isolation_level = None
        with self._lock:
            self._db.executescript(_SCHEMA)

    def _q(self, sql: str, args: tuple = ()) -> list[tuple]:
        with self._lock:
            return [tuple(r) for r in self._db.execute(sql, args).fetchall()]

    # ── archivos fijados ─────────────────────────────────────────────────────
    def pins(self, conv: str) -> list[str]:
        return [r[0] for r in self._q("SELECT path FROM thread_files WHERE conv=? ORDER BY ts, path", (conv,))]

    def set_pins(self, conv: str, paths: list[str]) -> list[str]:
        clean = list(dict.fromkeys(str(p).strip() for p in paths if str(p).strip()))[:MAX_PINS]
        now = time.time()
        with self._lock:
            self._q("DELETE FROM thread_files WHERE conv=?", (conv,))
            for i, p in enumerate(clean):
                self._q("INSERT INTO thread_files(conv, path, ts) VALUES (?,?,?)", (conv, p[:1000], now + i / 1e6))
        return clean

    # ── hallazgos ────────────────────────────────────────────────────────────
    def add_findings(self, conv: str, cp: int | None, source: str, findings: list[dict]) -> list[str]:
        ids = []
        with self._lock:
            for f in findings[:50]:
                fid = "h_" + uuid.uuid4().hex[:12]
                ids.append(fid)
                self._q("INSERT INTO thread_findings(id, conv, cp, source, ts, data) VALUES (?,?,?,?,?,?)",
                        (fid, conv, cp, str(source)[:60], time.time(), json.dumps(f, ensure_ascii=False)[:8000]))
            self._q("DELETE FROM thread_findings WHERE conv=? AND id NOT IN (SELECT id FROM thread_findings WHERE conv=? ORDER BY ts DESC LIMIT ?)",
                    (conv, conv, MAX_FINDINGS))
        return ids

    def findings(self, conv: str) -> list[dict]:
        rows = self._q("SELECT id, cp, source, state, ts, data FROM thread_findings WHERE conv=? ORDER BY ts, rowid", (conv,))
        return [{**json.loads(d), "id": i, "cp": cp, "source": s, "state": st, "ts": ts} for i, cp, s, st, ts, d in rows]

    def set_finding(self, conv: str, fid: str, state: str) -> bool:
        if state not in FINDING_STATES:
            raise ValueError(state)
        with self._lock:
            return self._db.execute("UPDATE thread_findings SET state=? WHERE id=? AND conv=?", (state, fid, conv)).rowcount > 0

    # ── recibos ──────────────────────────────────────────────────────────────
    def add_check(self, conv: str, cp: int | None, name: str, state: str, detail: str = "", **extra) -> str:
        cid = "c_" + uuid.uuid4().hex[:12]
        with self._lock:
            self._q("INSERT INTO thread_checks(id, conv, cp, name, state, ts, data) VALUES (?,?,?,?,?,?,?)",
                    (cid, conv, cp, str(name)[:80], state if state in CHECK_STATES else "unknown", time.time(),
                     json.dumps({"detail": str(detail)[-4000:], **extra}, ensure_ascii=False)))
            self._q("DELETE FROM thread_checks WHERE conv=? AND id NOT IN (SELECT id FROM thread_checks WHERE conv=? ORDER BY ts DESC LIMIT ?)",
                    (conv, conv, MAX_CHECKS))
        return cid

    def checks(self, conv: str) -> list[dict]:
        rows = self._q("SELECT id, cp, name, state, ts, data FROM thread_checks WHERE conv=? ORDER BY ts DESC, rowid DESC", (conv,))
        return [{**json.loads(d), "id": i, "cp": cp, "name": n, "state": st, "ts": ts} for i, cp, n, st, ts, d in rows]

    # ── ajustes de los hilos ─────────────────────────────────────────────────
    def setting(self, key: str, default=None):
        r = self._q("SELECT v FROM thread_settings WHERE k=?", (key,))
        return json.loads(r[0][0]) if r else default

    def set_setting(self, key: str, value) -> None:
        self._q("INSERT INTO thread_settings(k, v) VALUES (?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (key, json.dumps(value)))

    def drop(self, conv: str) -> None:
        with self._lock:
            for table in ("thread_files", "thread_findings", "thread_checks"):
                self._q(f"DELETE FROM {table} WHERE conv=?", (conv,))       # nosec B608 — nombres fijos


_STORES: dict[str, ThreadData] = {}


def data_for(data_dir: str | Path) -> ThreadData:
    key = str(Path(data_dir) / "code_threads.db")
    s = _STORES.get(key)
    if s is None:
        s = _STORES[key] = ThreadData(key)
    return s
