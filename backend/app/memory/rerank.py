"""rerank.py — reordenación léxica de los mejores fragmentos, SIN modelo (opt-in).

BM25 puntúa bolsas de palabras. Este paso mira dos cosas que BM25 ignora: cuántos términos DISTINTOS de la consulta
aparecen en el fragmento y cuán juntos están (ventana mínima que cubre los que aparecen). Se combina con la posición
original (RRF) para no tirar el trabajo del primer paso. No es un cross-encoder: es barato, determinista y local; si no
mejora hit@k en el conjunto dorado (tests/test_search_golden_14.py), no debe activarse.
"""
from __future__ import annotations

from app.memory import ranking as rk

PRIOR = 0.5            # peso de la posición original frente a cobertura+proximidad


def _min_window(positions: list[list[int]]) -> int | None:
    """Tamaño de la ventana mínima de tokens que contiene al menos una posición de cada lista no vacía."""
    listas = [p for p in positions if p]
    if len(listas) < 2:
        return None
    eventos = sorted((pos, i) for i, p in enumerate(listas) for pos in p)
    cuenta, tengo, mejor, izq = [0] * len(listas), 0, None, 0
    for der, (pr, ir) in enumerate(eventos):
        cuenta[ir] += 1
        if cuenta[ir] == 1:
            tengo += 1
        while tengo == len(listas):
            ancho = pr - eventos[izq][0] + 1
            mejor = ancho if mejor is None else min(mejor, ancho)
            il = eventos[izq][1]
            cuenta[il] -= 1
            if cuenta[il] == 0:
                tengo -= 1
            izq += 1
    return mejor


def score(query_terms: list[str], text: str) -> float:
    """0..1: cobertura de términos distintos (80 %) + proximidad (20 %)."""
    q = list(dict.fromkeys(query_terms))
    if not q:
        return 0.0
    toks = [rk.stem(w) for w in rk.tokens(text)]
    pos = [[i for i, t in enumerate(toks) if t == term] for term in q]
    cobertura = sum(1 for p in pos if p) / len(q)
    ventana = _min_window(pos)
    cerca = 0.0 if ventana is None else min(1.0, len(q) / ventana)
    return 0.8 * cobertura + 0.2 * cerca


def rerank(query: str, texts: list[str], order: list[int], top_n: int = 20) -> list[int]:
    """Reordena los `top_n` primeros de `order` (índices en `texts`); el resto queda detrás sin cambios."""
    cabeza, cola = order[:top_n], order[top_n:]
    if len(cabeza) < 2:
        return list(order)
    q = rk.content_terms(query)
    n = len(cabeza)
    comb = {}
    for pos, i in enumerate(cabeza):
        prior = 1.0 - pos / n
        comb[i] = PRIOR * prior + (1 - PRIOR) * score(q, texts[i])
    return sorted(cabeza, key=lambda i: (-comb[i], cabeza.index(i))) + cola
