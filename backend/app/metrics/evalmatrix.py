"""evalmatrix.py — matriz de evaluación (MLOps fase 5): casos × ejecuciones, para ver «qué cambio rompió algo».

Cada ejecución viene del informe JSON de `eval/quality_eval.py` (modelo + juez + nota 1-5 por caso). Un caso PASA con nota ≥ PASS_AT;
nota 0 = el juez no pudo puntuar (se muestra aparte, nunca como fallo ni como acierto). Una REGRESIÓN es un caso que pasaba en la
ejecución anterior y falla en la siguiente. Solo guarda ids, categorías y notas: nunca el texto de las preguntas ni de las respuestas.
"""
from __future__ import annotations

import re
import sqlite3
import time
from contextlib import contextmanager, closing
from pathlib import Path

from app.core.db import open_db

PASS_AT = 4
MAX_RUNS = 100
MAX_CASES = 500
_ID = re.compile(r"^[\w.\-]{1,64}$")


class EvalError(ValueError):
    pass


class EvalStore:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._c() as c:
            c.executescript("""
              CREATE TABLE IF NOT EXISTS runs(id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, label TEXT, model TEXT, judge TEXT, n INTEGER);
              CREATE TABLE IF NOT EXISTS cells(run_id INTEGER, case_id TEXT, category TEXT, score INTEGER, latency_ms INTEGER,
                                               PRIMARY KEY(run_id, case_id));""")

    @contextmanager
    def _c(self):
        with closing(open_db(self.path)) as conn, conn:
            conn.row_factory = sqlite3.Row
            yield conn

    def add(self, report: dict, label: str = "", ts: float | None = None) -> int:
        if not isinstance(report, dict) or not isinstance(report.get("results"), list):
            raise EvalError("el informe debe tener «results» (salida de eval/quality_eval.py --json)")
        res = report["results"]
        if not res or len(res) > MAX_CASES:
            raise EvalError(f"el informe debe tener entre 1 y {MAX_CASES} casos")
        cells, seen = [], set()
        for r in res:
            if not isinstance(r, dict) or not _ID.match(str(r.get("id", ""))):
                raise EvalError("cada caso necesita un «id» simple (letras, números, _ . -)")
            cid = str(r["id"])
            if cid in seen:
                raise EvalError(f"caso repetido: {cid}")
            seen.add(cid)
            try:
                score = int(r.get("score", 0))
                lat = int(r.get("latency_ms") or 0)
            except (TypeError, ValueError) as exc:
                raise EvalError(f"nota o latencia no numérica en {cid}") from exc
            if not 0 <= score <= 5:
                raise EvalError(f"la nota de {cid} debe estar entre 0 y 5")
            cells.append((cid, str(r.get("category", ""))[:40], score, max(0, lat)))
        model = str(report.get("model", ""))[:80]
        with self._c() as c:
            cur = c.execute("INSERT INTO runs(ts,label,model,judge,n) VALUES(?,?,?,?,?)",
                            (ts or time.time(), (label or model)[:60], model, str(report.get("judge", ""))[:80], len(cells)))
            rid = cur.lastrowid
            c.executemany("INSERT INTO cells VALUES(?,?,?,?,?)", [(rid, *x) for x in cells])
            old = [r["id"] for r in c.execute("SELECT id FROM runs ORDER BY id DESC LIMIT -1 OFFSET ?", (MAX_RUNS,))]
            for o in old:
                c.execute("DELETE FROM cells WHERE run_id=?", (o,))
                c.execute("DELETE FROM runs WHERE id=?", (o,))
        return rid

    def delete(self, run_id: int) -> bool:
        with self._c() as c:
            c.execute("DELETE FROM cells WHERE run_id=?", (run_id,))
            return c.execute("DELETE FROM runs WHERE id=?", (run_id,)).rowcount > 0

    def matrix(self, last: int = 6) -> dict:
        last = max(1, min(int(last), 12))
        with self._c() as c:
            runs = [dict(r) for r in c.execute("SELECT * FROM runs ORDER BY id DESC LIMIT ?", (last,))][::-1]
            if not runs:
                return {"runs": [], "cases": [], "regressions": [], "pass_at": PASS_AT}
            ids = [r["id"] for r in runs]
            marks = ",".join("?" * len(ids))
            cells = c.execute(f"SELECT * FROM cells WHERE run_id IN ({marks})", ids).fetchall()   # nosec B608: marcas «?»
        by_case: dict[str, dict] = {}
        for x in cells:
            d = by_case.setdefault(x["case_id"], {"id": x["case_id"], "category": x["category"], "cells": {}})
            d["cells"][x["run_id"]] = {"score": x["score"], "latency_ms": x["latency_ms"]}
        stats = {i: {"pass": 0, "fail": 0, "unjudged": 0} for i in ids}
        cases, regs = [], []
        for cid in sorted(by_case, key=lambda k: (by_case[k]["category"], k)):
            d = by_case[cid]
            row = []
            prev = None
            for rid in ids:
                cell = d["cells"].get(rid)
                if cell is None:
                    row.append(None)
                    continue
                st = "unjudged" if cell["score"] == 0 else ("pass" if cell["score"] >= PASS_AT else "fail")
                stats[rid][st] += 1
                regression = st == "fail" and prev == "pass"
                row.append({**cell, "status": st, "regression": regression})
                if regression:
                    regs.append({"case": cid, "run_id": rid})
                if st != "unjudged":
                    prev = st
            cases.append({"id": cid, "category": d["category"], "row": row})
        for r in runs:
            s = stats[r["id"]]
            judged = s["pass"] + s["fail"]
            r.update(s, pass_rate=round(100 * s["pass"] / judged, 1) if judged else None)
        return {"runs": runs, "cases": cases, "regressions": regs, "pass_at": PASS_AT}
