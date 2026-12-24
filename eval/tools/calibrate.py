"""Propone umbrales de `tool_budget` a partir de una curva de barrido — Fase 13.

    python eval/tools/ondemand.py --mode ollama --model qwen3:8b --sweep 4,8,16,31 --reps 3     # genera el JSON
    python eval/tools/calibrate.py eval/results/tools-live-qwen3_8b-*.json

Regla (heurística, NO una ley): `max_tools` = mayor N ofrecido cuyo éxito por intento queda a ≤ 0,05 del mejor de la curva; `max_tokens` =
tokens estimados de ese N. Solo PROPONE: no modifica `tool_budget.py`. Con pocas tareas los intervalos son anchos; cambia un umbral solo
si la diferencia con el actual es grande y se repite en más de un modelo del mismo tamaño.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, os.environ.get("ANDROMEDA_EVAL_BACKEND") or str(ROOT / "backend"))
sys.path.insert(0, str(Path(__file__).parent))

TOLERANCIA = 0.05


def propose(result: dict) -> dict:
    from ondemand_tasks import CATALOG

    from app.mcp import tool_budget as tb
    curva = []
    for modo, v in result["resumen"].items():
        if not modo.startswith("S"):
            continue
        n = int(modo[1:])
        curva.append({"n": n, "exito": v["exito_por_intento"]["tasa"], "tokens": tb.measure(CATALOG[:n])["tokens"]})
    curva.sort(key=lambda x: x["n"])
    if len(curva) < 3:
        return {"error": "hacen falta al menos 3 puntos de barrido (--sweep 4,8,16,31)"}
    mejor = max(c["exito"] for c in curva)
    ok = [c for c in curva if c["exito"] >= mejor - TOLERANCIA]
    punto = max(ok, key=lambda c: c["n"])
    pb = result.get("params_b")
    actual = tb.thresholds_for(pb)
    return {"modelo": result["modelo"], "params_b": pb, "curva": curva, "mejor_exito": mejor,
            "propuesta": {"max_tools": punto["n"], "max_tokens": punto["tokens"]},
            "actual": {"max_tools": actual.max_tools, "max_tokens": actual.max_tokens},
            "nota": "Estimación con catálogo sintético; los tokens salen de la estimación de 4 car./token."}


if __name__ == "__main__":
    for f in sys.argv[1:]:
        print(json.dumps(propose(json.loads(Path(f).read_text(encoding="utf-8"))), ensure_ascii=False, indent=2))
