"""core/rag_retrieval.py — recuperador híbrido con enrutado de identificadores, caché y reranker (Maestro 12 · AND-217/215).

Reutiliza `project_rag` (troceado, `Chunk`) y `memory.ranking` (BM25 con raíces, RRF); no duplica el índice del proyecto: es una
capa sobre una lista de fragmentos que además sabe de ESCRITURAS (`add_document` / `remove_document`).

AND-217
  · Enrutador por expresiones regulares: ticket (ABC-123), hash hexadecimal, UUID, código de error (E1234, ERR_X, 0xFF…).
    Una consulta con identificador va PRIMERO a la búsqueda léxica: los fragmentos que contienen el identificador literal
    encabezan el resultado; después, el resto fusionado.
  · Caché de consultas acotada (100 entradas, 5 min) VACIADA en cualquier escritura (añadir, reemplazar o borrar).
  · Peso de fusión configurable: `lex_weight`/`sem_weight` (o ANDROMEDA_RAG_FUSION_LEX / ANDROMEDA_RAG_FUSION_SEM).
AND-215
  · ~20 candidatos → cross-encoder local → 5. Sin reranker o con fallo: orden fusionado + aviso. La puntuación de cada
    resultado es la CRUDA del reranker (o BM25 crudo sin él), de modo que `min_score` se mantiene entre consultas.
    Con identificadores el reranker no se aplica (se conserva «identificador exacto primero»).
"""
from __future__ import annotations

import os
import re
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field

from app.core import cross_rerank as cr
from app.memory import project_rag as pr
from app.core.bm25 import fold
from app.memory import ranking as rk

CACHE_MAX = 100
CACHE_TTL_S = 300.0
EMBED_BATCH = 32          # fragmentos por llamada a embed_fn (AME-022): ceil(N/EMBED_BATCH) llamadas, no N

_ID_PATTERNS = (
    ("uuid", re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")),
    ("ticket", re.compile(r"\b[A-Z][A-Z0-9]{1,9}-\d{1,7}\b")),
    ("error", re.compile(r"\b(?:0x[0-9a-fA-F]{2,}|ERR(?:OR)?[-_ ]?\d{2,5}|E\d{3,5}|[A-Z]{2,}(?:_[A-Z0-9]+)+)\b")),
    ("hash", re.compile(r"\b(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{7,64}\b")),
)


def extract_identifiers(query: str) -> list[tuple[str, str]]:
    """[(tipo, identificador)] sin repetidos, en orden de aparición."""
    q = query or ""
    found: list[tuple[int, str, str]] = []
    taken: list[tuple[int, int]] = []
    for kind, rx in _ID_PATTERNS:
        for m in rx.finditer(q):
            if any(a < m.end() and m.start() < b for a, b in taken):
                continue                                         # ya cubierto por un patrón anterior (el UUID contiene hex)
            taken.append((m.start(), m.end()))
            found.append((m.start(), kind, m.group(0)))
    seen, out = set(), []
    for _, kind, ident in sorted(found):
        if fold(ident) not in seen:
            seen.add(fold(ident))
            out.append((kind, ident))
    return out


def _env_weight(name: str, default: float) -> float:
    try:
        return max(0.0, float(os.environ.get(name, default)))
    except ValueError:
        return default


def weighted_rrf(lists: list[list[int]], weights: list[float], k: int = rk.RRF_K) -> dict[int, float]:
    out: dict[int, float] = {}
    for lst, w in zip(lists, weights, strict=True):
        for pos, i in enumerate(lst):
            out[i] = out.get(i, 0.0) + w / (k + pos + 1)
    return out


@dataclass(frozen=True)
class Result:
    index: int
    path: str
    title: str
    text: str
    score: float                  # CRUDA: del reranker si se aplicó; si no, BM25 (o coseno si es solo-vectorial)
    score_kind: str               # rerank | bm25 | cosine | exact
    rank: int
    # señales SEPARADAS (AME-021): None = esa señal no existe para el candidato (no es un 0 léxico)
    bm25: float | None = None
    cosine: float | None = None
    rrf: float | None = None
    rerank: float | None = None


@dataclass
class Outcome:
    results: list[Result]
    route: str = "hybrid"         # lexical (identificador) | hybrid
    identifiers: list[str] = field(default_factory=list)
    reranked: bool = False
    cached: bool = False
    warnings: list[str] = field(default_factory=list)


class Retriever:
    def __init__(self, corpus: dict[str, str] | None = None, *, chunker: Callable[[str, str], list] = pr.split_chunks,
                 reranker: cr.CrossReranker | None = None, embed_fn: Callable[[list[str]], list] | None = None,
                 cache_max: int = CACHE_MAX, cache_ttl_s: float = CACHE_TTL_S, lex_weight: float | None = None,
                 sem_weight: float | None = None, candidates: int = cr.CANDIDATES, keep: int = cr.KEEP,
                 min_score: float | None = None, clock: Callable[[], float] = time.monotonic,
                 min_rerank: float | None = None, min_bm25: float | None = None, min_cosine: float | None = None,
                 embed_batch: int = EMBED_BATCH, embedder_id: str | None = None):
        self.chunker, self.reranker, self.embed_fn = chunker, reranker, embed_fn
        self.rerank_enabled = reranker is not None
        self.lex_weight = _env_weight("ANDROMEDA_RAG_FUSION_LEX", 1.0) if lex_weight is None else lex_weight
        self.sem_weight = _env_weight("ANDROMEDA_RAG_FUSION_SEM", 1.0) if sem_weight is None else sem_weight
        self.candidates, self.keep, self.min_score = candidates, keep, min_score
        # umbrales por señal: `min_score` (histórico) = umbral del RERANKER; BM25 y coseno tienen el suyo (None = sin umbral)
        self.min_rerank = min_score if min_rerank is None else min_rerank
        self.min_bm25, self.min_cosine = min_bm25, min_cosine
        self.embed_batch, self.embedder_id = max(1, int(embed_batch)), embedder_id
        self.embed_calls = 0
        self._version = 0
        self._cache_max, self._ttl, self._clock = cache_max, cache_ttl_s, clock
        self._cache: OrderedDict[tuple, tuple[float, Outcome]] = OrderedDict()
        self.cache_hits = self.cache_misses = 0
        self._docs: dict[str, str] = {}
        self.chunks: list = []
        self._vecs: dict[tuple, list] = {}                         # (embedder, dim, sha) → vector
        self._bm: rk.BM25 | None = None
        for p, t in (corpus or {}).items():
            self._docs[p] = t
        self._rebuild()

    # ── escrituras: todas vacían la caché ─────────────────────────────────
    def _rebuild(self) -> None:
        self.chunks = [c for p in sorted(self._docs) for c in self.chunker(p, self._docs[p])]
        self._bm = rk.BM25([f"{c.path} {c.title} {c.text}" for c in self.chunks]) if self.chunks else None
        self._version += 1
        vivos = {c.sha for c in self.chunks}                     # purga de vectores huérfanos (fragmentos que ya no existen)
        self._vecs = {k: v for k, v in self._vecs.items() if k[2] in vivos}
        self._cache.clear()

    def add_document(self, path: str, text: str) -> None:
        self._docs[path] = text
        self._rebuild()

    def remove_document(self, path: str) -> bool:
        if path not in self._docs:
            self._cache.clear()
            return False
        del self._docs[path]
        self._rebuild()
        return True

    def clear_cache(self) -> None:
        self._cache.clear()

    # ── búsqueda ──────────────────────────────────────────────────────────
    def _texts(self) -> list[str]:
        return [f"{c.path} {c.title} {c.text}" for c in self.chunks]

    def _embedder_key(self) -> str:
        """Identidad del embedder: `embedder_id` explícito o atributos habituales de la función (modelo/nombre)."""
        f = self.embed_fn
        dim = next((getattr(f, a) for a in ("dim", "dimension") if isinstance(getattr(f, a, None), int)), None)
        suf = f"/{dim}" if dim else ""                          # la dimensión declarada forma parte de la identidad (y de la clave de caché)
        if self.embedder_id:
            return self.embedder_id + suf
        for a in ("model_id", "model", "name"):
            v = getattr(f, a, None)
            if isinstance(v, str) and v:
                return v + suf
        return (getattr(f, "__qualname__", None) or type(f).__name__) + suf

    def _ensure_vectors(self, dim: int) -> None:
        """Vectoriza POR LOTES los fragmentos que faltan (ceil(N/embed_batch) llamadas). La clave incluye embedder y dimensión."""
        emb = self._embedder_key()
        for k in [k for k in self._vecs if k[:2] != (emb, dim)]:
            del self._vecs[k]                                   # vectores de otro modelo/dimensión: no se mezclan ni se acumulan
        falta: dict[str, str] = {}
        for c in self.chunks:
            if (emb, dim, c.sha) not in self._vecs:
                falta.setdefault(c.sha, c.text)
        items = list(falta.items())
        for a in range(0, len(items), self.embed_batch):
            lote = items[a:a + self.embed_batch]
            self.embed_calls += 1
            vs = self.embed_fn([t for _, t in lote])
            if len(vs) != len(lote):
                raise ValueError("embed_fn devolvió un número de vectores distinto al de textos")
            for (sha, _), v in zip(lote, vs, strict=True):
                if len(v) == dim:
                    self._vecs[(emb, dim, sha)] = v

    def _vector_for(self, i: int, dim: int | None = None) -> list | None:
        c = self.chunks[i]
        if dim is None:
            ks = [k for k in self._vecs if k[2] == c.sha and k[0] == self._embedder_key()]
            return self._vecs[ks[0]] if ks else None
        return self._vecs.get((self._embedder_key(), dim, c.sha))

    def search(self, query: str, k: int | None = None) -> Outcome:
        k = k or self.keep
        key = (fold(query or "").strip(), k, self.rerank_enabled and self.reranker is not None, self.lex_weight,
               self.sem_weight, self.min_rerank, self.min_bm25, self.min_cosine, self._version,
               self._embedder_key() if self.embed_fn is not None else None,
               getattr(self.reranker, "name", None) if self.reranker is not None else None)
        now = self._clock()
        hit = self._cache.get(key)
        if hit and now - hit[0] <= self._ttl:
            self._cache.move_to_end(key)
            self.cache_hits += 1
            return Outcome(**{**hit[1].__dict__, "cached": True, "results": list(hit[1].results)})
        self._cache.pop(key, None)
        self.cache_misses += 1
        out = self._search(query or "", k)
        self._cache[key] = (now, out)
        while len(self._cache) > self._cache_max:
            self._cache.popitem(last=False)
        return out

    def _search(self, query: str, k: int) -> Outcome:
        if not self.chunks or self._bm is None:
            return Outcome([])
        q = rk.content_terms(query)
        sc = self._bm.score(q) if q else [0.0] * len(self.chunks)
        lex = sorted(((i, s) for i, s in enumerate(sc) if s > 0), key=lambda x: -x[1])
        bm = dict(lex)
        listas, pesos = [[i for i, _ in lex]], [self.lex_weight]
        cos: dict[int, float] = {}
        if self.embed_fn is not None:
            try:
                qv = self.embed_fn([query])[0]
                self._ensure_vectors(len(qv))
                cos = {}
                for i in range(len(self.chunks)):
                    v = self._vector_for(i, len(qv))
                    c = pr._cos(qv, v) if v is not None else None
                    if c is not None and c >= pr.COSINE_MIN:
                        cos[i] = c
                listas.append([i for i, _ in sorted(cos.items(), key=lambda x: -x[1])])
                pesos.append(self.sem_weight)
            except Exception:                                     # noqa: BLE001 — sin embeddings es BM25 puro
                cos = {}
        fus = weighted_rrf([x for x in listas if x], [w for x, w in zip(listas, pesos, strict=True) if x])
        fusionado = sorted(fus, key=lambda i: -fus[i])
        ids = extract_identifiers(query)

        def mk(i: int, n: int, kind: str | None = None, rer: float | None = None) -> Result:
            b, cs = bm.get(i), cos.get(i)
            if kind is None:
                kind = "bm25" if b is not None else "cosine"
            sc = rer if kind == "rerank" else (b if b is not None else (cs if cs is not None else 0.0))
            return Result(i, self.chunks[i].path, self.chunks[i].title, self.chunks[i].text, round(sc, 4), kind, n,
                          None if b is None else round(b, 4), None if cs is None else round(cs, 4),
                          round(fus.get(i, 0.0), 6), None if rer is None else round(rer, 4))
        warnings: list[str] = []
        if ids:
            lit = [fold(v) for _, v in ids]
            hay = self._texts()
            exactos = sorted((i for i in range(len(self.chunks)) if any(t in fold(hay[i]) for t in lit)),
                             key=lambda i: (-bm.get(i, 0.0), i))
            resto = [i for i in fusionado if i not in set(exactos)]
            orden = exactos + resto
            ex = set(exactos)
            res = [mk(i, n, "exact" if i in ex else None) for n, i in enumerate(orden[:k])]
            res = self._thresh(res)
            return Outcome(res, "lexical", [v for _, v in ids], False, False, warnings)
        cand = fusionado[:self.candidates]
        if self.rerank_enabled and self.reranker is not None:
            o = cr.rerank(query, self._texts(), cand, self.reranker, candidates=self.candidates, keep=k)
            if o.warning:
                warnings.append(o.warning)
            if o.applied:
                res = [mk(i, n, "rerank", o.raw_scores[i]) for n, i in enumerate(o.order)]
                return Outcome(self._thresh(res), "hybrid", [], True, False, warnings)
            cand = o.order
        res = [mk(i, n) for n, i in enumerate(cand[:k])]
        return Outcome(self._thresh(res), "hybrid", [], False, False, warnings)

    def _thresh(self, res: list[Result]) -> list[Result]:
        """Cada señal con SU umbral (AME-021): rerank → `min_rerank` (= `min_score`); BM25 → `min_bm25`; coseno → `min_cosine`.
        Un candidato léxico+vectorial pasa si alguna de sus señales presentes pasa su umbral; uno solo-vectorial NO se mide
        contra BM25. Los resultados «exact» (identificador literal) nunca se filtran."""
        out = []
        for r in res:
            if r.score_kind == "exact":
                out.append(r)
            elif r.score_kind == "rerank":
                if self.min_rerank is None or (r.rerank is not None and r.rerank >= self.min_rerank):
                    out.append(r)
            else:
                lex_ok = r.bm25 is not None and (self.min_bm25 is None or r.bm25 >= self.min_bm25)
                sem_ok = r.cosine is not None and (self.min_cosine is None or r.cosine >= self.min_cosine)
                if lex_ok or sem_ok:
                    out.append(r)
        return out

    # ── banco propio (AND-220) ────────────────────────────────────────────
    def search_fn(self, k: int = 5) -> Callable[[str], list]:
        """Adaptador para `retrieval_bench.run_bench`: [(ruta, puntuación)] (vacío = abstención)."""
        return lambda q: [(r.path, r.score) for r in self.search(q, k).results]

    def calibrate_reranker(self, pairs, k: int = 5) -> dict:
        """Mide el banco con y sin reranker y deja `rerank_enabled` según `decide_enable` (se desactiva si no mejora)."""
        from app.memory import retrieval_bench as rb
        if self.reranker is None:
            self.rerank_enabled = False
            return {"enable": False, "reason": "sin reranker disponible"}
        self.rerank_enabled = False
        base = rb.run_bench(self.search_fn(k), pairs, k)
        self.rerank_enabled = True
        rer = rb.run_bench(self.search_fn(k), pairs, k)
        dec = cr.decide_enable(base, rer)
        self.rerank_enabled = dec["enable"]
        self.clear_cache()
        return {**dec, "base": base, "reranked": rer}
