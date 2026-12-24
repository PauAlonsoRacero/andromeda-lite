"""core/coordinator/store.py — persistencia del coordinador (SQLite, `coordinator.db` en la carpeta de datos).

Solo guarda lo que ni `TaskRepository` ni `RunStore` guardan: modo opt-in por proyecto, bandeja de entrada, objetivo/dependencias/
aceptación/snapshot de cada tarea coordinada, mensajes de seguimiento, propuestas de integración y estado de continuidad.
Los textos del usuario son DATOS; los snapshots guardan huellas, nunca el texto de las instrucciones ni secretos.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from pathlib import Path

from app.core.db import open_db

MAX_TEXT = 4000
_SCHEMA = """
CREATE TABLE IF NOT EXISTS projects(project_id TEXT PRIMARY KEY, enabled INTEGER NOT NULL DEFAULT 0, goal TEXT NOT NULL DEFAULT '',
  updated REAL);
CREATE TABLE IF NOT EXISTS inbox(id TEXT PRIMARY KEY, project_id TEXT NOT NULL, text_hash TEXT NOT NULL, text TEXT NOT NULL, ts REAL,
  kind TEXT NOT NULL, task_id TEXT, UNIQUE(project_id, text_hash));
CREATE TABLE IF NOT EXISTS ctasks(id TEXT PRIMARY KEY, project_id TEXT NOT NULL, title TEXT NOT NULL, goal TEXT NOT NULL,
  deps TEXT NOT NULL DEFAULT '[]', owned TEXT NOT NULL DEFAULT '[]', acceptance TEXT NOT NULL DEFAULT '[]', state TEXT NOT NULL,
  run_id TEXT, job_id TEXT, snapshot TEXT, accepted INTEGER NOT NULL DEFAULT 0, accepted_by TEXT, accepted_ts REAL,
  inbox_id TEXT, created REAL, seq INTEGER);
CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL, text TEXT NOT NULL, ts REAL, kind TEXT);
CREATE TABLE IF NOT EXISTS proposals(id TEXT PRIMARY KEY, task_id TEXT NOT NULL, project_id TEXT, rel TEXT NOT NULL, base_hash TEXT, base_text TEXT,
  new_text TEXT NOT NULL, new_hash TEXT NOT NULL, diff TEXT, status TEXT NOT NULL, reason TEXT, outside_scope INTEGER NOT NULL DEFAULT 0,
  backup TEXT, backup_exists INTEGER NOT NULL DEFAULT 0, created REAL, decided REAL, decided_by TEXT);
CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY, v TEXT NOT NULL);
"""


def norm_text(t: str) -> str:
    return re.sub(r"\s+", " ", str(t or "").strip().lower())


def text_hash(t: str) -> str:
    return hashlib.sha256(norm_text(t).encode("utf-8")).hexdigest()[:24]


class CoordinatorStore:
    def __init__(self, path: str | Path, *, clock=time.time) -> None:
        self.path, self.clock = Path(path), clock
        self.lock = threading.RLock()
        self.db = open_db(self.path, check_same_thread=False)
        self.db.executescript(_SCHEMA)

    def close(self) -> None:
        with self.lock:
            self.db.close()

    # ── proyectos (opt-in) ──────────────────────────────────────────────────
    def set_enabled(self, pid: str, on: bool, goal: str | None = None) -> dict:
        with self.lock, self.db:
            cur = self.db.execute("SELECT goal FROM projects WHERE project_id=?", (pid,)).fetchone()
            g = str(goal if goal is not None else (cur[0] if cur else ""))[:MAX_TEXT]
            self.db.execute("INSERT INTO projects(project_id,enabled,goal,updated) VALUES(?,?,?,?) ON CONFLICT(project_id) DO UPDATE SET "
                            "enabled=excluded.enabled, goal=excluded.goal, updated=excluded.updated", (pid, int(bool(on)), g, self.clock()))
        return self.project(pid)

    def project(self, pid: str) -> dict:
        with self.lock:
            r = self.db.execute("SELECT enabled,goal,updated FROM projects WHERE project_id=?", (pid,)).fetchone()
        return {"project_id": pid, "enabled": bool(r and r[0]), "goal": r[1] if r else "", "updated": r[2] if r else None}

    # ── bandeja ─────────────────────────────────────────────────────────────
    def inbox_find(self, pid: str, h: str) -> dict | None:
        with self.lock:
            r = self.db.execute("SELECT id,kind,task_id,ts FROM inbox WHERE project_id=? AND text_hash=?", (pid, h)).fetchone()
        return None if r is None else {"id": r[0], "kind": r[1], "task_id": r[2], "ts": r[3]}

    def inbox_add(self, entry_id: str, pid: str, text: str, kind: str, task_id: str | None = None) -> None:
        with self.lock, self.db:
            self.db.execute("INSERT INTO inbox(id,project_id,text_hash,text,ts,kind,task_id) VALUES(?,?,?,?,?,?,?)",
                            (entry_id, pid, text_hash(text), str(text)[:MAX_TEXT], self.clock(), kind, task_id))

    def inbox_list(self, pid: str, limit: int = 100) -> list[dict]:
        with self.lock:
            rows = self.db.execute("SELECT id,text,ts,kind,task_id FROM inbox WHERE project_id=? ORDER BY ts DESC, rowid DESC LIMIT ?",
                                   (pid, limit)).fetchall()
        return [{"id": r[0], "text": r[1], "ts": r[2], "kind": r[3], "task_id": r[4]} for r in rows]

    # ── tareas coordinadas ──────────────────────────────────────────────────
    _COLS = ("id", "project_id", "title", "goal", "deps", "owned", "acceptance", "state", "run_id", "job_id", "snapshot", "accepted",
             "accepted_by", "accepted_ts", "inbox_id", "created", "seq")

    def _task(self, r) -> dict:
        d = dict(zip(self._COLS, r, strict=True))
        for k in ("deps", "owned", "acceptance"):
            d[k] = json.loads(d[k] or "[]")
        d["snapshot"] = json.loads(d["snapshot"]) if d["snapshot"] else None
        d["accepted"] = bool(d["accepted"])
        return d

    def task_add(self, t: dict) -> None:
        with self.lock, self.db:
            n = self.db.execute("SELECT COALESCE(MAX(seq),0)+1 FROM ctasks").fetchone()[0]
            self.db.execute("INSERT INTO ctasks(id,project_id,title,goal,deps,owned,acceptance,state,inbox_id,created,seq) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                            (t["id"], t["project_id"], t["title"][:120], t["goal"][:MAX_TEXT], json.dumps(t.get("deps") or []),
                             json.dumps(t.get("owned") or []), json.dumps(t.get("acceptance") or []), t.get("state", "proposed"),
                             t.get("inbox_id"), self.clock(), n))

    def task_get(self, tid: str) -> dict | None:
        with self.lock:
            r = self.db.execute(f"SELECT {','.join(self._COLS)} FROM ctasks WHERE id=?", (tid,)).fetchone()   # nosec B608 — _COLS constante
        return None if r is None else self._task(r)

    def task_list(self, pid: str | None = None) -> list[dict]:
        with self.lock:
            q = f"SELECT {','.join(self._COLS)} FROM ctasks"                                                  # nosec B608 — _COLS constante
            rows = self.db.execute(q + (" WHERE project_id=?" if pid is not None else "") + " ORDER BY seq", (pid,) if pid is not None else ()).fetchall()
        return [self._task(r) for r in rows]

    def task_update(self, tid: str, **fields) -> None:
        allowed = {"state", "run_id", "job_id", "snapshot", "accepted", "accepted_by", "accepted_ts", "deps", "owned", "acceptance"}
        bad = set(fields) - allowed
        if bad:
            raise ValueError(f"campos no actualizables: {sorted(bad)}")
        sets, vals = [], []
        for k, v in fields.items():
            if k in ("snapshot", "deps", "owned", "acceptance"):
                v = json.dumps(v) if v is not None else None
            elif k == "accepted":
                v = int(bool(v))
            sets.append(f"{k}=?")
            vals.append(v)
        if not sets:
            return
        with self.lock, self.db:
            self.db.execute(f"UPDATE ctasks SET {','.join(sets)} WHERE id=?", (*vals, tid))                   # nosec B608 — nombres validados arriba

    def message_add(self, tid: str, text: str, kind: str = "followup") -> None:
        with self.lock, self.db:
            self.db.execute("INSERT INTO messages(task_id,text,ts,kind) VALUES(?,?,?,?)", (tid, str(text)[:MAX_TEXT], self.clock(), kind))

    def messages(self, tid: str) -> list[dict]:
        with self.lock:
            rows = self.db.execute("SELECT text,ts,kind FROM messages WHERE task_id=? ORDER BY id", (tid,)).fetchall()
        return [{"text": r[0], "ts": r[1], "kind": r[2]} for r in rows]

    # ── clave/valor (continuidad) ───────────────────────────────────────────
    def kv_get(self, k: str, default=None):
        with self.lock:
            r = self.db.execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
        return default if r is None else json.loads(r[0])

    def kv_set(self, k: str, v) -> None:
        with self.lock, self.db:
            self.db.execute("INSERT INTO kv(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, json.dumps(v)))
