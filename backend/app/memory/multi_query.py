"""memory/multi_query.py — preguntas con varios hechos: una búsqueda por parte (MEM-MQ, 30-nov).

Problema medido: con nomic-embed-text el banco de memoria da 0,6 en «entre sesiones»: en «¿Qué estudio y dónde hago las
prácticas?» llega un recuerdo y el otro no. El vector de una pregunta con dos temas queda a medio camino de los dos recuerdos
(con dos temas ortogonales el coseno con cada uno es ≈ 1/√2 ≈ 0,71, por debajo de `SEMANTIC_ONLY_MIN` = 0,72) y la parte que no
comparte palabras con su recuerdo se queda fuera. La literatura de RAG multi-salto hace lo mismo con un LLM (descomponer en
sub-preguntas, buscar cada una conservando la original y fusionar: «Question Decomposition for RAG», 2025, +15 pt Hits@4 en
MultiHop-RAG), pero un LLM por consulta cuesta segundos en local. Aquí se parte por CONJUNCIONES y signos, sin modelo:

  · partes: «y / e / i / and / ni», «;», «?» intermedios y «, y …» (es/ca/en). La «i» catalana solo en minúscula (el «I» inglés es
    pronombre). Cada parte debe tener al menos un término con contenido que no sea débil (AUD-MEM-10); si no, no se parte.
  · máx. 3 partes; la consulta completa SIEMPRE se busca (como en el artículo) y manda el primer puesto.
  · fusión por cobertura: 1.º el mejor de la consulta completa, luego el mejor de cada parte que aún no esté, y después el resto
    de la completa y de las partes por turnos, hasta `k`. Ningún resultado nuevo se salta las puertas de `_rank` (umbral léxico,
    `SEMANTIC_ONLY_MIN`, ámbito, categoría, caducidad, rechazados): la abstención no empeora por construcción.
  · coste: un embedding de consulta más por parte (modelo de embeddings, no el LLM) y un `_rank` más por parte.
  · `ANDROMEDA_MEM_MULTIQUERY=0` lo apaga (para medir A/B en el Mac con `eval/memory/run.py --sin-multiconsulta`).
"""
from __future__ import annotations

import asyncio
import os
import re

from app.memory import ranking as rk

MAX_PARTES = 3

_CORTE = re.compile(r"\s*(?:[;¿?]+|,?\s+(?:y|e|ni|and|(?-i:i))\s+)\s*", re.I)


def activo() -> bool:
    return os.environ.get("ANDROMEDA_MEM_MULTIQUERY", "1").strip().lower() not in ("0", "false", "no", "off")


def _util(parte: str) -> bool:
    t = set(rk.content_terms(parte))
    return bool(t - rk.WEAK_TERMS)


def partes(consulta: str) -> list[str]:
    """Sub-consultas de una pregunta con varios hechos; [] si no hay al menos dos partes útiles."""
    trozos = [p.strip(" ,.:¡!¿?") for p in _CORTE.split(consulta or "")]
    trozos = [p for p in trozos if p]
    if len(trozos) < 2 or not all(_util(p) for p in trozos):
        return []
    if len(trozos) > MAX_PARTES:                    # el resto va con la última parte (no se pierde texto)
        trozos = trozos[: MAX_PARTES - 1] + [" ".join(trozos[MAX_PARTES - 1:])]
    return trozos


def fusionar(base: list[dict], por_parte: list[list[dict]], k: int) -> list[dict]:
    """Cobertura primero: mejor de la completa, mejor de cada parte, y luego por turnos. Sin duplicados, como mucho `k`."""
    out: list[dict] = []
    vistos: set[str] = set()

    def add(r: dict) -> None:
        if r["id"] not in vistos and len(out) < k:
            vistos.add(r["id"])
            out.append(r)

    if base:
        add(base[0])
    for lst in por_parte:
        if lst:
            add(lst[0])
    colas = [base[1:]] + [lst[1:] for lst in por_parte]
    i = 0
    while len(out) < k and any(i < len(c) for c in colas):
        for c in colas:
            if i < len(c):
                add(c[i])
        i += 1
    return out


async def rank(store, query: str, qvec, k: int, category, min_similarity: float, now, include_history: bool,
               scope: str | None) -> list[dict]:
    """`store._rank` de la consulta completa y, si es una pregunta con varios hechos, de cada parte; fusionado."""
    base = await asyncio.to_thread(store._rank, query, qvec, k, category, min_similarity, now, include_history, scope)
    ps = partes(query) if activo() else []
    if not ps:
        return base
    por_parte = []
    for p in ps:
        pv = None
        if qvec is not None:                        # sin vector de la completa (modo palabras) tampoco se pide para las partes
            try:
                pv = await store.embed.embed_one(p, "query")
            except Exception:                       # noqa: BLE001 — sin vector de la parte se busca por palabras
                pv = None
        por_parte.append(await asyncio.to_thread(store._rank, p, pv, k, category, min_similarity, now, include_history,
                                                 scope, False))
    return fusionar(base, por_parte, k)
