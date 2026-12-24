"""store.py — almacén local de Andromeda Dev (SQLite, WAL, migraciones por `user_version`, journal append-only).

· Un solo escritor serializado por un candado de proceso; lecturas en conexiones propias.
· El journal tiene `seq` monótona por campaña y es la fuente para reconstruir el estado tras un fallo.
· Ningún registro guarda contenido de mensajes ni de archivos: solo metadatos, tamaños, huellas y tiempos ([U] 1 regla 17).
· Los datos sintéticos llevan `origin = 'synthetic'` y se pueden quitar sin tocar nada más.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path

MIGRATIONS: list[str] = [
    # v1
    """
    CREATE TABLE campaigns (
      id TEXT PRIMARY KEY, name TEXT NOT NULL, preset TEXT, state TEXT NOT NULL, epoch INTEGER NOT NULL DEFAULT 0,
      origin TEXT NOT NULL DEFAULT 'simulated',            -- simulated | synthetic | real
      host TEXT, sha TEXT, model TEXT, ollama_version TEXT, flags TEXT,
      plan TEXT NOT NULL, cursor INTEGER NOT NULL DEFAULT 0,
      created_utc REAL NOT NULL, started_utc REAL, ended_utc REAL, active_ms REAL NOT NULL DEFAULT 0, paused_ms REAL NOT NULL DEFAULT 0,
      fingerprint TEXT, release_status TEXT, pause_mode TEXT, pause_reason TEXT, profile_dir TEXT, total_steps INTEGER NOT NULL DEFAULT 0
    );
    CREATE TABLE journal (
      campaign_id TEXT NOT NULL, seq INTEGER NOT NULL, ts_utc REAL NOT NULL, kind TEXT NOT NULL, data TEXT NOT NULL,
      PRIMARY KEY (campaign_id, seq)
    );
    CREATE TABLE trials (
      id TEXT PRIMARY KEY, campaign_id TEXT NOT NULL, idx INTEGER NOT NULL, op_id TEXT NOT NULL, scenario TEXT,
      attempt INTEGER NOT NULL DEFAULT 1, restarted_from TEXT, thermal TEXT NOT NULL DEFAULT 'warm',  -- cold_process|cold_cache|cold_model|warm
      outcome TEXT NOT NULL, cause TEXT, wall_ms REAL, warmup INTEGER NOT NULL DEFAULT 0, effect_key TEXT,
      contaminated INTEGER NOT NULL DEFAULT 0, started_utc REAL, meta TEXT
    );
    CREATE INDEX trials_campaign ON trials(campaign_id, idx);
    CREATE INDEX trials_op ON trials(op_id);
    CREATE TABLE spans (
      trial_id TEXT NOT NULL, span_id TEXT NOT NULL, parent TEXT, category TEXT NOT NULL, name TEXT NOT NULL,
      start_ms REAL NOT NULL, end_ms REAL NOT NULL, PRIMARY KEY (trial_id, span_id)
    );
    CREATE TABLE metrics (
      trial_id TEXT NOT NULL, name TEXT NOT NULL, value REAL, unit TEXT, source TEXT NOT NULL DEFAULT 'measured'   -- measured|estimated|unavailable
    );
    CREATE INDEX metrics_trial ON metrics(trial_id);
    CREATE TABLE histograms (
      id INTEGER PRIMARY KEY AUTOINCREMENT, op_id TEXT NOT NULL, scenario TEXT NOT NULL DEFAULT '', metric TEXT NOT NULL, thermal TEXT NOT NULL, host TEXT,
      campaign_id TEXT, origin TEXT NOT NULL, created_utc REAL NOT NULL, data TEXT NOT NULL
    );
    CREATE INDEX hist_op ON histograms(op_id, thermal);
    CREATE TABLE checkpoints (
      campaign_id TEXT NOT NULL, seq INTEGER NOT NULL, ts_utc REAL NOT NULL, version INTEGER NOT NULL, body TEXT NOT NULL, sha256 TEXT NOT NULL,
      PRIMARY KEY (campaign_id, seq)
    );
    CREATE TABLE scenario_results (
      campaign_id TEXT NOT NULL, scenario TEXT NOT NULL, outcome TEXT NOT NULL, PRIMARY KEY (campaign_id, scenario)
    );
    CREATE TABLE findings (
      id TEXT PRIMARY KEY, title TEXT NOT NULL, state TEXT NOT NULL, severity TEXT, source TEXT, detail TEXT, created_utc REAL NOT NULL
    );
    CREATE TABLE settings (k TEXT PRIMARY KEY, v TEXT NOT NULL);
    """,
    # v2 — observatorio de Lite: observaciones muestreadas y hallazgos con evidencia + propuesta
    """
    ALTER TABLE findings ADD COLUMN rule TEXT;
    ALTER TABLE findings ADD COLUMN evidence TEXT;
    ALTER TABLE findings ADD COLUMN n INTEGER;
    ALTER TABLE findings ADD COLUMN proposal TEXT;
    ALTER TABLE findings ADD COLUMN updated_utc REAL;
    ALTER TABLE findings ADD COLUMN seen_count INTEGER NOT NULL DEFAULT 1;
    CREATE TABLE observations (ts REAL NOT NULL, source TEXT NOT NULL, key TEXT NOT NULL, value REAL, meta TEXT);
    CREATE INDEX obs_key ON observations(source, key, ts);
    """,
    # v3 — inventario de la API de Lite (estructura y métricas numéricas; nunca contenido de usuario)
    """
    CREATE TABLE lite_inventory (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, lite_version TEXT, openapi INTEGER NOT NULL, n_ops INTEGER NOT NULL, n_probed INTEGER NOT NULL, data TEXT NOT NULL);
    """,
    # v4 — cache state and thermal state become separate columns (`thermal` is kept as-is for compatibility)
    """
    ALTER TABLE trials ADD COLUMN cache_state TEXT NOT NULL DEFAULT 'unknown';   -- cold_process|cold_cache|cold_model|warm|unknown
    ALTER TABLE trials ADD COLUMN thermal_state TEXT NOT NULL DEFAULT 'unknown'; -- nominal|limited|unknown (never assumed nominal)
    ALTER TABLE trials ADD COLUMN thermal_source TEXT;                           -- pmset|unavailable|...
    ALTER TABLE trials ADD COLUMN contamination TEXT NOT NULL DEFAULT 'unknown';  -- clean|contaminated|unknown (`contaminated` stays 1 only when proven)
    ALTER TABLE trials ADD COLUMN contamination_source TEXT;                      -- proc_stat|ps|loadavg|unavailable
    UPDATE trials SET cache_state = thermal;
    """,
    # v5 — audit journal of state-changing API actions: action name, target id, outcome and UTC time. Never a token, a body or any user content.
    """
    CREATE TABLE audit_log (id INTEGER PRIMARY KEY AUTOINCREMENT, ts_utc REAL NOT NULL, action TEXT NOT NULL, target TEXT NOT NULL DEFAULT '', outcome TEXT NOT NULL);
    CREATE INDEX audit_ts ON audit_log(ts_utc);
    """,
]


def _dumps(o) -> str:
    return json.dumps(o, ensure_ascii=False, separators=(",", ":"))


class Store:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        created = not self.path.parent.exists()
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if created and os.name == "posix":
            os.chmod(self.path.parent, 0o700)                # mkdir's mode is masked by the umask; a directory we did not create is left alone
        self._private_files()
        self._wlock = threading.RLock()
        self._local = threading.local()
        with self._conn() as c:
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA synchronous=NORMAL")
        self._migrate()

    def _private_files(self) -> None:
        """Database, WAL and shm files are owner-only (0600). They are created empty first so SQLite never creates them with the umask's mode."""
        if os.name != "posix":
            return
        for suffix in ("", "-wal", "-shm"):
            p = str(self.path) + suffix
            try:
                os.close(os.open(p, os.O_CREAT | os.O_WRONLY, 0o600))
                os.chmod(p, 0o600)
            except OSError:
                pass

    # conexiones por hilo
    def _conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "c", None)
        if c is None:
            from app.core.db import open_db
            c = open_db(self.path, timeout=15, check_same_thread=False)
            c.isolation_level = None
            c.row_factory = sqlite3.Row
            self._local.c = c
        return c

    @contextmanager
    def tx(self):
        """Transacción de escritura serializada."""
        with self._wlock:
            c = self._conn()
            c.execute("BEGIN IMMEDIATE")
            try:
                yield c
                c.execute("COMMIT")
            except BaseException:
                c.execute("ROLLBACK")
                raise

    def q(self, sql: str, args: tuple = ()) -> list[dict]:
        return [dict(r) for r in self._conn().execute(sql, args).fetchall()]

    def one(self, sql: str, args: tuple = ()) -> dict | None:
        r = self._conn().execute(sql, args).fetchone()
        return dict(r) if r else None

    def _migrate(self) -> None:
        c = self._conn()
        ver = c.execute("PRAGMA user_version").fetchone()[0]
        for i in range(ver, len(MIGRATIONS)):
            # cada migración es atómica: o se aplica entera con su user_version o no se aplica
            with self._wlock:
                c.executescript("BEGIN;" + MIGRATIONS[i] + f"PRAGMA user_version={i + 1};COMMIT;")

    @property
    def version(self) -> int:
        return self._conn().execute("PRAGMA user_version").fetchone()[0]

    # ── journal ──────────────────────────────────────────────────────────────────────────────────────────────
    def journal(self, campaign_id: str, kind: str, data: dict | None = None, c: sqlite3.Connection | None = None) -> int:
        """Añade un evento con seq monótona por campaña. Devuelve la seq."""
        def _do(cx):
            row = cx.execute("SELECT COALESCE(MAX(seq),0)+1 FROM journal WHERE campaign_id=?", (campaign_id,)).fetchone()
            seq = row[0]
            cx.execute("INSERT INTO journal(campaign_id,seq,ts_utc,kind,data) VALUES(?,?,?,?,?)", (campaign_id, seq, time.time(), kind, _dumps(data or {})))
            return seq
        if c is not None:
            return _do(c)
        with self.tx() as cx:
            return _do(cx)

    def journal_since(self, campaign_id: str, after: int = 0, limit: int = 500) -> list[dict]:
        rows = self.q("SELECT seq,ts_utc,kind,data FROM journal WHERE campaign_id=? AND seq>? ORDER BY seq LIMIT ?", (campaign_id, after, limit))
        for r in rows:
            r["data"] = json.loads(r["data"])
        return rows

    # ── audit journal (SEC-17) ───────────────────────────────────────────────────────────────────────────────
    def audit(self, action: str, target: str = "", outcome: str = "ok") -> None:
        with self.tx() as c:
            c.execute("INSERT INTO audit_log(ts_utc,action,target,outcome) VALUES(?,?,?,?)", (time.time(), str(action)[:60], str(target)[:80], str(outcome)[:20]))

    def audit_recent(self, limit: int = 100) -> list[dict]:
        rows = self.q("SELECT id,ts_utc,action,target,outcome FROM audit_log ORDER BY id DESC LIMIT ?", (limit,))
        return rows[::-1]

    # ── ajustes ──────────────────────────────────────────────────────────────────────────────────────────────
    def get_setting(self, k: str, default=None):
        r = self.one("SELECT v FROM settings WHERE k=?", (k,))
        return json.loads(r["v"]) if r else default

    def set_setting(self, k: str, v) -> None:
        with self.tx() as c:
            c.execute("INSERT INTO settings(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, _dumps(v)))

    # ── mantenimiento ────────────────────────────────────────────────────────────────────────────────────────
    def clear_synthetic(self) -> int:
        """Quita SOLO lo marcado como sintético. No toca campañas simuladas ni reales."""
        with self.tx() as c:
            ids = [r[0] for r in c.execute("SELECT id FROM campaigns WHERE origin='synthetic'").fetchall()]
            for cid in ids:
                for sql in ("DELETE FROM journal WHERE campaign_id=?", "DELETE FROM checkpoints WHERE campaign_id=?",
                            "DELETE FROM scenario_results WHERE campaign_id=?",
                            "DELETE FROM metrics WHERE trial_id IN (SELECT id FROM trials WHERE campaign_id=?)",
                            "DELETE FROM spans WHERE trial_id IN (SELECT id FROM trials WHERE campaign_id=?)",
                            "DELETE FROM trials WHERE campaign_id=?", "DELETE FROM campaigns WHERE id=?"):
                    c.execute(sql, (cid,))
            c.execute("DELETE FROM histograms WHERE origin='synthetic'")
            c.execute("DELETE FROM findings WHERE source='synthetic'")
        return len(ids)

    def disk_usage(self) -> dict:
        total = 0
        for suffix in ("", "-wal", "-shm"):
            p = Path(str(self.path) + suffix)
            if p.exists():
                total += p.stat().st_size
        return {"bytes": total}
