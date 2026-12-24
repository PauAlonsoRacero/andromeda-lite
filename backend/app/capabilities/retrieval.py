"""retrieval.py — AND-315: recuperación híbrida local (BM25 + embeddings por rango recíproco) con K dinámico y abstención."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Callable

from app.core.bm25 import fold, idf, term_score

from .embedder import Embedder, VersionedIndex
from .registry import Capability

_STOP = frozenset("el la los las un una unos unas de del al y o que en con por para es se mi me te lo le su sus este esta estos estas "
                  "the a an of to in on for and or is are be my me it this that with by from at as please quiero puedes favor haz hazme "
                  "dame necesito can you i".split())
_TOK = re.compile(r"[a-z0-9]+")
COS_FLOOR_DEFAULT = 0.25      # por embebedor; se calibra con el banco (AND-325)
LEX_EVIDENCE = 0.34           # fracción de términos de la consulta que deben aparecer para contar como evidencia léxica


def tokens(text: str) -> list[str]:
    return [w for w in _TOK.findall(fold(text)) if len(w) > 2 and w not in _STOP]


def _stem(w: str) -> str:
    return w[:5]


def bm25(query: str, docs: dict[str, str]) -> dict[str, float]:
    q = {_stem(w) for w in tokens(query)}
    toks = {i: [_stem(w) for w in tokens(t)] for i, t in docs.items()}
    n = len(toks) or 1
    avg = (sum(len(t) for t in toks.values()) / n) or 1.0
    df = {w: sum(1 for t in toks.values() if w in t) for w in q}
    out = {}
    for i, t in toks.items():
        s = sum(term_score(idf(n, df[w]), t.count(w), len(t), avg) for w in q if df[w] and w in t)
        out[i] = s
    return out


def lexical_overlap(query: str, text: str) -> float:
    q = {_stem(w) for w in tokens(query)}
    if not q:
        return 0.0
    d = {_stem(w) for w in tokens(text)}
    return len(q & d) / len(q)


def rrf(rankings: list[list[str]], k: int = 60) -> dict[str, float]:
    out: dict[str, float] = {}
    for r in rankings:
        for pos, i in enumerate(r):
            out[i] = out.get(i, 0.0) + 1.0 / (k + pos + 1)
    return out


@dataclass
class Hit:
    id: str
    score: float
    bm25: float = 0.0
    cos: float = 0.0
    lex: float = 0.0
    confidence: float = 0.0


@dataclass
class Retrieval:
    hits: list[Hit] = field(default_factory=list)       # solo los K elegidos
    pool: list[str] = field(default_factory=list)       # top 20 antes de decidir K (para medir recall@20)
    k: int = 0
    reason: str = ""
    margin: float = 1.0                                 # confianza de la 1.ª menos la de la mejor RIVAL (1.0 = sin rival): ambigüedad de la elección


def dynamic_k(confs: list[float], max_k: int = 5) -> tuple[int, str]:
    """K a partir de la FORMA de las confianzas (ordenadas desc.): una dominante → 1; dos cercanas → 2; cúmulo → ventana ancha."""
    if not confs:
        return 0, "sin evidencia (K=0)"
    confs = sorted(confs, reverse=True)                 # 5-dic: llegan en orden de fusión (RRF), no de confianza; la forma exige descendente
    if len(confs) == 1 or confs[0] >= 1.4 * confs[1]:
        return 1, "una dominante"
    if confs[0] >= 1.15 * confs[1] and (len(confs) < 3 or confs[1] >= 1.15 * confs[2]):
        return 2, "dos candidatas"
    n = sum(1 for c in confs if c >= 0.8 * confs[0])
    return min(max_k, max(2, n)), "cúmulo ambiguo"


class HybridRetriever:
    def __init__(self, embedder: Embedder | None = None, index: VersionedIndex | None = None, *, reranker: Callable | None = None,
                 cos_floor: float = COS_FLOOR_DEFAULT, w_cos: float = 0.6):
        self.embedder, self.index, self.reranker = embedder, index, reranker
        self.cos_floor, self.w_cos = cos_floor, w_cos

    def sync(self, registry) -> dict:
        if self.embedder is None or self.index is None:
            return {}
        return self.index.sync(registry.index_items(), self.embedder)

    def search(self, query: str, candidates: list[Capability], *, max_k: int = 5, use_embeddings: bool = True) -> Retrieval:
        if not candidates or not tokens(query):
            return Retrieval(reason="sin candidatas o consulta vacía (K=0)")
        by_id = {c.id: c for c in candidates}
        docs = {c.id: " ".join(c.texts()) for c in candidates}
        b = bm25(query, docs)
        rank_b = [i for i, s in sorted(b.items(), key=lambda x: -x[1]) if s > 0]
        cos: dict[str, float] = {}
        dense = use_embeddings and self.embedder is not None and self.index is not None
        if dense:
            cos = self.index.search(self.embedder.embed_query(query), allowed=set(by_id))
        rank_c = [i for i, s in sorted(cos.items(), key=lambda x: -x[1]) if s >= self.cos_floor]
        fused = rrf([r for r in (rank_b, rank_c) if r])
        order = sorted(fused, key=lambda i: -fused[i])
        if self.reranker and order:
            sc = list(self.reranker(query, [docs[i] for i in order[:20]]))
            top = [i for _, i in sorted(zip(sc, order[:20], strict=False), key=lambda x: -x[0])]
            order = top + order[20:]
        pool = order[:20]
        hits = []
        for i in order:
            lex = lexical_overlap(query, docs[i])
            c = max(cos.get(i, 0.0), 0.0)
            conf = (self.w_cos * c + (1 - self.w_cos) * lex) if dense else lex
            ev = (c >= self.cos_floor) or lex >= LEX_EVIDENCE
            if ev:
                hits.append(Hit(i, fused[i], b.get(i, 0.0), c, lex, conf))
        if not hits:
            return Retrieval(pool=pool, reason="ruido o puntuación bajo el suelo (K=0)")
        k, why = dynamic_k([h.confidence for h in hits], max_k)
        rivales = [h.confidence for h in hits[1:]]
        margen = round(hits[0].confidence - max(rivales), 4) if rivales else 1.0
        return Retrieval(hits=hits[:k], pool=pool, k=k, reason=why, margin=margen)


def recall_at(pool: list[str], expected: str | None, n: int = 20) -> bool | None:
    return None if expected is None else expected in pool[:n]
