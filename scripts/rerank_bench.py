#!/usr/bin/env python3
"""Mide el reranker con modelo REAL sobre el conjunto difícil (tests/data/golden_hard.py). Necesita Ollama en marcha.

    python scripts/rerank_bench.py qwen3:4b [llama3.2:3b ...]   [--url http://127.0.0.1:11434] [--top-n 8]

Imprime hit@1, hit@3, hit@5, MRR y segundos por consulta, con BM25 como base. Es la única forma de saber si un modelo
concreto merece activarse (ANDROMEDA_RERANK_MODEL=<modelo>): en los tests solo hay modelos simulados."""
import argparse
import asyncio
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "backend"), str(ROOT / "tests" / "data")]

import golden_hard as gh  # noqa: E402
from app.agent.ollama_chat import make_chat  # noqa: E402
from app.core import project_rag as pr  # noqa: E402
from app.core.model_rerank import model_rerank  # noqa: E402
from app.core.search_eval import evaluate  # noqa: E402

CH = [c for p, t in gh.DOCS.items() for c in pr.split_chunks(p, t)]
TX = [f"{c.path} {c.title} {c.text}" for c in CH]


async def ordenes(chat, top_n):
    res, usados, t0 = {}, 0, time.monotonic()
    for caso in gh.CASES:
        base = pr.hybrid_rank(CH, caso["query"], k=len(CH))
        if chat is None:
            res[caso["query"]] = base
            continue
        nuevo, info = await model_rerank(chat, caso["query"], TX, base, top_n=top_n)
        usados += info["used"]
        res[caso["query"]] = nuevo
    return res, usados, (time.monotonic() - t0) / len(gh.CASES)


def informe(nombre, res, usados, seg):
    f = lambda q: [TX[i] for i in res[q]]  # noqa: E731
    r1, r3, r5 = (evaluate(f, gh.CASES, k=k) for k in (1, 3, 5))
    print(f"{nombre:22} hit@1 {r1['hit_at_k']:.2f}  hit@3 {r3['hit_at_k']:.2f}  hit@5 {r5['hit_at_k']:.2f}  "
          f"MRR {r5['mrr']:.2f}  {seg:5.1f} s/consulta  respuestas válidas {usados}/{len(gh.CASES)}")


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("models", nargs="+")
    ap.add_argument("--url", default="http://127.0.0.1:11434")
    ap.add_argument("--top-n", type=int, default=8)
    a = ap.parse_args()
    informe("BM25 (base)", *(await ordenes(None, a.top_n)))
    for m in a.models:
        chat = make_chat(a.url, m, timeout=60.0, options={"temperature": 0, "num_ctx": 4096})
        informe(m, *(await ordenes(chat, a.top_n)))
    print("\nSi un modelo no sube hit@1 y MRR frente a BM25, o tarda demasiado, déjalo apagado.")


if __name__ == "__main__":
    asyncio.run(main())
