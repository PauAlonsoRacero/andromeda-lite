"""Evalúa el camino de memoria de producción con el lector sintético de P40."""
import asyncio
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from eval import memory_eval as bench


if __name__ == "__main__":
    from app.memory.recall import MEMORY_BUDGET_TOKENS
    bench.CONFIGS = ("produccion",)
    bench.PRESUPUESTOS = (MEMORY_BUDGET_TOKENS,)
    report = asyncio.run(bench.run(bench.load_set()))
    print(json.dumps({k:v for k,v in report.items() if k != "filas"},ensure_ascii=False))
