"""
core/bm25.py — Piezas ÚNICAS de BM25 (Okapi) que comparten el RAG, la memoria y el índice de herramientas.

Antes había tres copias de la misma fórmula (`rag/bm25.py`, `memory/ranking.py`, `mcp/tool_budget.py`) y tres de la
normalización con acentos. Aquí vive lo común; cada módulo conserva SU tokenizador (difieren a propósito: el RAG usa `\\w+`,
la memoria añade raíces y stopwords, las herramientas separan camelCase y `_`), así que los resultados no cambian.
"""
from __future__ import annotations

import math
import unicodedata

K1 = 1.5
B = 0.75


def fold(text: str) -> str:
    """Minúsculas y sin acentos (NFKD sin marcas combinantes): «Canción» → «cancion»."""
    text = text or ""
    if text.isascii():                                   # sin acentos que quitar: el recorrido letra a letra no aporta nada
        return text.lower()
    t = unicodedata.normalize("NFKD", text)
    return "".join(c for c in t if not unicodedata.combining(c)).lower()


def idf(n_docs: int, doc_freq: int) -> float:
    """IDF de Okapi con suavizado `+1` (nunca negativo)."""
    return math.log(1 + (n_docs - doc_freq + 0.5) / (doc_freq + 0.5))


def term_score(idf_value: float, freq: float, doc_len: float, avg_len: float, k1: float = K1, b: float = B) -> float:
    """Aporte de un término a la puntuación de un documento."""
    if not freq:
        return 0.0
    return idf_value * freq * (k1 + 1) / (freq + k1 * (1 - b + b * doc_len / (avg_len or 1)))
