"""
agent_spans.py — Pasos del agente medidos (cascada y herramientas) para los gráficos de MLOps (1.3, fase 2).

Hasta ahora las llamadas a herramientas solo vivían en memoria durante el trabajo. Aquí se guardan, al
terminar cada turno del agente, el INICIO y la DURACIÓN de cada paso (llamada al modelo o herramienta), si
salió bien y si el usuario lo denegó. NO se guardan argumentos ni resultados (podrían contener datos del
usuario): solo el nombre de la herramienta, los tiempos y los recuentos de tokens.
En incógnito no se registra nada (el EventBus no despacha). Se conservan como mucho MAX_RUNS turnos.

AND-29: el coste NUNCA se inventa. `cost_usd=None` es «coste desconocido»; `0.0` es «coste conocido y nulo» (modelo local).
Cada paso con tokens declara su origen (`usage_source`: «reported» = lo informó el proveedor/runtime, «estimated» = lo
calculó Andromeda); sin etiqueta consta «unlabeled». `run_ref` enlaza el turno con la ejecución del RunStore (id textual).
"""
from __future__ import annotations

import sqlite3
import time
from pathlib import Path

from app.core.db import open_db

MAX_RUNS = 500
USAGE_SOURCES = ("reported", "estimated")
COST_STATUS = ("unknown", "partial", "known")
SCHEMA = """
CREATE TABLE IF NOT EXISTS agent_runs(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, model TEXT, rounds INTEGER, total_ms REAL, cancelled INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS agent_spans(
  run_id INTEGER NOT NULL REFERENCES agent_runs(id) ON DELETE CASCADE, seq INTEGER NOT NULL,
  kind TEXT NOT NULL, name TEXT NOT NULL, start_ms REAL NOT NULL, ms REAL NOT NULL,
  ok INTEGER NOT NULL, denied INTEGER DEFAULT 0, tokens_in INTEGER, tokens_out INTEGER, PRIMARY KEY(run_id, seq));
CREATE INDEX IF NOT EXISTS ix_agent_runs_ts ON agent_runs(ts);
"""
_NEW_COLS = {   # AND-29: columnas añadidas (bases existentes se migran con ALTER, sin tocar lo guardado)
    "agent_runs": (("run_ref", "TEXT"), ("cost_usd", "REAL"), ("cost_status", "TEXT"), ("usage_source", "TEXT")),
    "agent_spans": (("usage_source", "TEXT"), ("cost_usd", "REAL")),
}


def _num(v) -> float | None:
    """Coste válido (finito y >= 0) o None = desconocido. Un 0.0 explícito se conserva como 0."""
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f and f not in (float("inf"),) and f >= 0 else None


def _fuente(s: dict) -> str | None:
    v = s.get("usage_source")
    return v if v in USAGE_SOURCES else None


def summarize_usage(spans: list[dict]) -> dict:
    """Resumen de uso de un turno. Coste: unknown (ningún paso de modelo lo informa) · partial · known. Nunca 0 por defecto."""
    llm = [s for s in spans if s.get("kind") != "tool"]
    costs = [_num(s.get("cost_usd")) for s in llm]
    known = [c for c in costs if c is not None]
    status = "unknown" if not known else ("known" if len(known) == len(costs) else "partial")
    con_tokens = [s for s in llm if s.get("tokens_in") is not None or s.get("tokens_out") is not None]
    labels = {_fuente(s) or "unlabeled" for s in con_tokens}
    return {"cost_usd": round(sum(known), 8) if known else None, "cost_status": status,
            "usage_source": (next(iter(labels)) if len(labels) == 1 else "mixed") if labels else None,
            "tokens_in": sum(int(s.get("tokens_in") or 0) for s in con_tokens) if con_tokens else None,
            "tokens_out": sum(int(s.get("tokens_out") or 0) for s in con_tokens) if con_tokens else None}


class AgentSpanStore:
    def __init__(self, path: Path | str):
        self.path = Path(path)

    def _conn(self) -> sqlite3.Connection:
        c = open_db(self.path)
        c.row_factory = sqlite3.Row
        c.executescript(SCHEMA)
        for tabla, cols in _NEW_COLS.items():
            have = {r[1] for r in c.execute(f"PRAGMA table_info({tabla})")}
            for nombre, tipo in cols:
                if nombre not in have:
                    c.execute(f"ALTER TABLE {tabla} ADD COLUMN {nombre} {tipo}")
        c.execute("CREATE INDEX IF NOT EXISTS ix_agent_runs_ref ON agent_runs(run_ref)")
        return c

    def save(self, *, model: str, rounds: int, spans: list[dict], total_ms: float, cancelled: bool = False,
             ts: float | None = None, run_ref: str | None = None) -> int | None:
        """Guarda un turno (ts = INICIO del turno; por defecto, ahora − duración). Sin pasos no guarda nada."""
        if not spans:
            return None
        u = summarize_usage(spans)
        c = self._conn()
        try:
            cur = c.execute("INSERT INTO agent_runs(ts,model,rounds,total_ms,cancelled,run_ref,cost_usd,cost_status,usage_source) "
                            "VALUES(?,?,?,?,?,?,?,?,?)",
                            (ts if ts is not None else time.time() - float(total_ms) / 1000.0, (model or "")[:120], int(rounds), float(total_ms),
                             int(cancelled), (str(run_ref)[:80] if run_ref else None), u["cost_usd"], u["cost_status"], u["usage_source"]))
            rid = cur.lastrowid
            c.executemany(
                "INSERT INTO agent_spans(run_id,seq,kind,name,start_ms,ms,ok,denied,tokens_in,tokens_out,usage_source,cost_usd) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                [(rid, i, s["kind"], str(s["name"])[:80], float(s["start_ms"]), float(s["ms"]), int(bool(s.get("ok", True))),
                  int(bool(s.get("denied"))), s.get("tokens_in"), s.get("tokens_out"), _fuente(s),
                  _num(s.get("cost_usd")) if s["kind"] != "tool" else None) for i, s in enumerate(spans)])
            c.execute("DELETE FROM agent_runs WHERE id <= (SELECT id FROM agent_runs ORDER BY id DESC LIMIT 1 OFFSET ?)", (MAX_RUNS,))
            c.commit()
            return rid
        finally:
            c.close()

    def runs(self, limit: int = 30) -> list[dict]:
        if not self.path.exists():
            return []
        c = self._conn()
        try:
            return [dict(r) for r in c.execute(
                "SELECT r.id, r.ts, r.model, r.rounds, r.total_ms, r.cancelled, r.run_ref, r.cost_usd, r.cost_status, r.usage_source, "
                "(SELECT COUNT(*) FROM agent_spans s WHERE s.run_id=r.id) AS steps, "
                "(SELECT COUNT(*) FROM agent_spans s WHERE s.run_id=r.id AND s.ok=0 AND s.denied=0) AS errors "
                "FROM agent_runs r ORDER BY r.id DESC LIMIT ?", (limit,))]
        finally:
            c.close()

    def run(self, run_id: int) -> dict | None:
        if not self.path.exists():
            return None
        c = self._conn()
        try:
            r = c.execute("SELECT id, ts, model, rounds, total_ms, cancelled, run_ref, cost_usd, cost_status, usage_source FROM agent_runs WHERE id=?", (run_id,)).fetchone()
            if r is None:
                return None
            spans = [dict(s) for s in c.execute(
                "SELECT seq, kind, name, start_ms, ms, ok, denied, tokens_in, tokens_out, usage_source, cost_usd FROM agent_spans WHERE run_id=? ORDER BY seq", (run_id,))]
            return {**dict(r), "spans": spans}
        finally:
            c.close()

    def by_ref(self, run_ref: str) -> dict | None:
        """Turno (con sus pasos) enlazado a una ejecución del RunStore; el más reciente si hay varios."""
        if not self.path.exists() or not run_ref:
            return None
        c = self._conn()
        try:
            r = c.execute("SELECT id FROM agent_runs WHERE run_ref=? ORDER BY id DESC LIMIT 1", (str(run_ref),)).fetchone()
        finally:
            c.close()
        return self.run(r["id"]) if r else None

    def turn_rows(self, since: float) -> list[dict]:
        """Turnos para el resumen: {ts, total_ms, cancelled, failed}. Falló = su última llamada al modelo acabó mal."""
        if not self.path.exists():
            return []
        c = self._conn()
        try:
            return [dict(r) for r in c.execute(
                "SELECT r.ts, r.total_ms, r.cancelled, COALESCE((SELECT s.ok=0 FROM agent_spans s WHERE s.run_id=r.id AND s.kind<>'tool' "
                "ORDER BY s.seq DESC LIMIT 1), 0) AS failed FROM agent_runs r WHERE r.ts >= ? ORDER BY r.ts DESC", (since,))]
        finally:
            c.close()

    def tool_rows(self, since: float, limit: int = 50_000) -> list[dict]:
        """Filas planas de herramientas para las métricas: {ts, name, ms, ok, denied}."""
        if not self.path.exists():
            return []
        c = self._conn()
        try:
            return [dict(r) for r in c.execute(
                "SELECT r.ts + s.start_ms/1000.0 AS ts, s.name AS tool, s.ms AS ms, s.ok AS ok, s.denied AS denied "
                "FROM agent_spans s JOIN agent_runs r ON r.id=s.run_id WHERE s.kind='tool' AND r.ts >= ? "
                "ORDER BY r.ts DESC LIMIT ?", (since, limit))]
        finally:
            c.close()
