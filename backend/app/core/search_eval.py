"""search_eval.py — métricas de recuperación sobre un conjunto dorado (hit@k, MRR).

Un «caso» es {"query": str, "gold": [str, ...]}: `gold` son subcadenas que debe contener el fragmento correcto
(ruta + título + texto). Un acierto es que algún fragmento entre los k primeros contenga TODAS las subcadenas de algún gold.
"""
from __future__ import annotations

from collections.abc import Callable


def _es_acierto(texto: str, gold: list[str]) -> bool:
    low = texto.lower()
    return all(g.lower() in low for g in gold)


def evaluate(rank_fn: Callable[[str], list[str]], cases: list[dict], k: int = 5) -> dict:
    """`rank_fn(query)` devuelve los textos de los fragmentos en orden. Devuelve hit@k, MRR y los casos fallados."""
    hits, rr, fallos = 0, 0.0, []
    for c in cases:
        textos = rank_fn(c["query"])
        pos = next((i for i, t in enumerate(textos) if _es_acierto(t, c["gold"])), None)
        if pos is not None and pos < k:
            hits += 1
        if pos is not None:
            rr += 1.0 / (pos + 1)
        else:
            fallos.append(c["query"])
        if pos is not None and pos >= k:
            fallos.append(c["query"])
    n = len(cases) or 1
    return {"cases": len(cases), "k": k, "hit_at_k": round(hits / n, 3), "mrr": round(rr / n, 3), "misses": fallos}
