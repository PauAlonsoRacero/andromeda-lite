"""golden.py — golden set + regresión pass^k + candidatos «salió mal» (Fase 6.5). Todo local; nada sale del equipo.

· pass^k: un caso solo cuenta como superado si pasa las k ejecuciones (k=3 por defecto): mide FIABILIDAD, no suerte.
· Nivel 1 (sin modelo): comprobadores deterministas sobre una salida simulada/grabada. Nivel 2 (nocturno, con modelo): mismo runner con un modelo real
  — NO se ha ejecutado con modelos reales.
· «Salió mal»: crea un caso CANDIDATO local (opt-in). Solo guarda metadatos y el texto que el usuario acepta guardar; no se promociona solo.
"""
from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Callable
from pathlib import Path

CHECKS: dict[str, Callable[[str, dict], bool]] = {
    "contains": lambda out, a: str(a["text"]).lower() in out.lower(),
    "not_contains": lambda out, a: str(a["text"]).lower() not in out.lower(),
    "max_chars": lambda out, a: len(out) <= int(a["n"]),
    "min_chars": lambda out, a: len(out) >= int(a["n"]),
    "json_valid": lambda out, a: _is_json(out),
}


def _is_json(s: str) -> bool:
    try:
        json.loads(s)
        return True
    except ValueError:
        return False


def evaluate(case: dict, output: str) -> tuple[bool, list[str]]:
    fails = []
    for chk in case.get("checks", []):
        fn = CHECKS.get(chk.get("type", ""))
        if fn is None:
            fails.append(f"comprobador desconocido: {chk.get('type')}")
        elif not fn(output, chk):
            fails.append(f"{chk['type']}({chk.get('text', chk.get('n', ''))})")
    return not fails, fails


def pass_k(case: dict, runner: Callable[[dict], str], k: int = 3) -> dict:
    """Ejecuta el caso k veces; superado solo si TODAS pasan."""
    runs = []
    for _ in range(k):
        try:
            ok, fails = evaluate(case, runner(case))
        except Exception as exc:                          # noqa: BLE001 — un fallo del runner es un fallo del caso
            ok, fails = False, [f"excepción: {type(exc).__name__}"]
        runs.append({"ok": ok, "fails": fails})
    return {"id": case["id"], "passed": all(r["ok"] for r in runs), "pass_rate": sum(r["ok"] for r in runs) / k, "runs": runs}


def run_suite(cases: list[dict], runner: Callable[[dict], str], k: int = 3, *, baseline: dict[str, bool] | None = None) -> dict:
    res = [pass_k(c, runner, k) for c in cases]
    regress = [r["id"] for r in res if baseline and baseline.get(r["id"]) and not r["passed"]]
    return {"k": k, "total": len(res), "passed": sum(r["passed"] for r in res), "results": res, "regressions": regress,
            "ok": not regress}


class GoldenStore:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._c() as c:
            c.execute("CREATE TABLE IF NOT EXISTS cases(id TEXT PRIMARY KEY, status TEXT NOT NULL, ts REAL NOT NULL, body TEXT NOT NULL)")

    def _c(self):
        from ..core.db import open_db
        return open_db(self.path)

    def add_candidate(self, case_id: str, *, prompt: str, note: str = "", model: str = "", opt_in: bool = False) -> dict:
        if opt_in is not True:
            raise PermissionError("guardar un caso candidato requiere tu aprobación explícita")
        body = {"id": case_id, "prompt": prompt[:4000], "note": note[:500], "model": model[:80], "checks": []}
        with self._c() as c:
            c.execute("INSERT OR REPLACE INTO cases VALUES(?,?,?,?)", (case_id, "candidate", time.time(), json.dumps(body, ensure_ascii=False)))
        return body

    def promote(self, case_id: str, checks: list[dict]) -> None:
        """Un candidato pasa a golden solo cuando una persona le pone comprobadores."""
        if not checks:
            raise ValueError("un caso golden necesita al menos un comprobador")
        with self._c() as c:
            row = c.execute("SELECT body FROM cases WHERE id=?", (case_id,)).fetchone()
            if not row:
                raise KeyError(case_id)
            body = json.loads(row[0])
            body["checks"] = checks
            c.execute("UPDATE cases SET status='golden', body=? WHERE id=?", (json.dumps(body, ensure_ascii=False), case_id))

    def list(self, status: str | None = None) -> list[dict]:
        with self._c() as c:
            rows = c.execute("SELECT status, body FROM cases" + (" WHERE status=?" if status else "") + " ORDER BY ts", (status,) if status else ()).fetchall()  # nosec B608 — solo interpola constantes internas; los valores van como parámetros
        return [{**json.loads(b), "status": s} for s, b in rows]
