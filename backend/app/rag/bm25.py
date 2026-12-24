"""
rag/bm25.py — Recuperación local de documentos (RAG) sin dependencias.

Núcleo del RAG de Andromeda Pro: un índice BM25 (Okapi) implementado en Python
puro, con persistencia JSON en el directorio de datos. No requiere embeddings
ni servicios externos, así que funciona 100% offline desde el primer segundo;
cuando hay Ollama disponible, la capa superior puede re-rankear con embeddings
(mejora opcional, no dependencia).

Diseño:
  - Los documentos se trocean en chunks (~700 chars con solape) al indexar.
  - BM25 clásico (k1=1.5, b=0.75) sobre tokens normalizados (minúsculas, sin
    acentos, \\w+). Suficiente para docs técnicos y notas de proyecto.
  - Escritura atómica del índice para sobrevivir cierres bruscos.
"""
from __future__ import annotations

import atexit
import json
import logging
import os
import re
import threading
import time
import weakref
from collections import Counter
from pathlib import Path

from app.core.bm25 import fold, idf as _idf, term_score
_K1 = 1.5
_B = 0.75
_CHUNK_SIZE = 700
_CHUNK_OVERLAP = 120

# Tope del índice. El índice se carga entero en memoria en cada consulta, así
# que sin límite la app se degrada poco a poco a medida que se indexa más, sin
# que el usuario entienda por qué. Al superarlo se descartan los documentos
# menos usados, no los más antiguos: un manual de referencia consultado a
# diario debe sobrevivir a un borrador que se indexó ayer y nadie ha vuelto a
# mirar.
_MAX_CHUNKS = 5000
_MAX_DOCUMENTS = 500
_MAX_QUERY_CHARS = 2000           # AUD-013: tope de la consulta (el coste crece con sus términos)
_MAX_QUERY_TERMS = 64
_MAX_K = 50

logger = logging.getLogger("andromeda.rag")

try:
    from app.observability import diagnostics as diag
except Exception:                                        # pragma: no cover
    class _Nulo:                                         # el registro nunca es obligatorio
        @staticmethod
        def log(*a, **k): pass
        @staticmethod
        def is_enabled(): return False
    diag = _Nulo()

_lock = threading.Lock()
_VIVOS: "weakref.WeakSet[BM25Index]" = weakref.WeakSet()     # R9: índices con escritura diferida, para volcarlos al apagar


def _flush_all() -> None:
    for ix in list(_VIVOS):
        try:
            ix.flush()
        except Exception:                                        # noqa: BLE001 — al apagar, un fallo de disco no debe romper el cierre
            pass


atexit.register(_flush_all)


def flush_delay_s() -> float:
    """Retardo de la escritura diferida del índice (ANDROMEDA_RAG_FLUSH_S, por defecto 1 s). 0 = escribir al instante (antes)."""
    try:
        return max(0.0, float(os.environ.get("ANDROMEDA_RAG_FLUSH_S", "1.0")))
    except ValueError:
        return 1.0


def _normalize(text: str) -> list[str]:
    """minúsculas + sin acentos + tokens \\w+ (>=2 chars)."""
    return [w for w in re.findall(r"\w+", fold(text)) if len(w) >= 2]


def chunk_text(text: str, size: int = _CHUNK_SIZE, overlap: int = _CHUNK_OVERLAP) -> list[str]:
    """Trocea por párrafos, agrupando hasta ~size con solape entre chunks."""
    paras = [p.strip() for p in re.split(r"\n\s*\n", text or "") if p.strip()]
    chunks: list[str] = []
    buf = ""
    for p in paras:
        if len(buf) + len(p) + 2 <= size:
            buf = f"{buf}\n\n{p}" if buf else p
            continue
        if buf:
            chunks.append(buf)
        # párrafo enorme: cortar duro con solape
        while len(p) > size:
            chunks.append(p[:size])
            p = p[size - overlap:]
        buf = p
    if buf:
        chunks.append(buf)
    return chunks


class BM25Index:
    """Índice BM25 incremental y persistente."""

    def __init__(self, path: str | Path, persist: bool = True, prune: bool = True):
        self.path = Path(path)
        # prune=False: índices en memoria que deben contenerlo TODO (el de skills). Con el tope de 5.000 fragmentos, al
        # activar los plugins de Claude se expulsaban las skills de fábrica, que se indexan primero (07/11/2026).
        self._prune = prune
        self.persist = persist        # False: índice solo en memoria (no toca el disco)
        # chunks: [{id, doc_id, text, meta, tokens(len), tf}]
        self.chunks: list[dict] = []
        self.df: Counter = Counter()          # doc-frequency por término
        self._lookup = None
        self._dirty = False
        self._last_write = float("-inf")
        self._timer: threading.Timer | None = None
        if persist:
            for otro in list(_VIVOS):                    # leer-lo-escrito entre instancias: vuelca lo pendiente de la misma ruta
                if otro is not self and otro._dirty and otro.path == self.path:
                    otro.flush()
            self._load()
            _VIVOS.add(self)

    # ── persistencia ──────────────────────────────────────────────────────
    def _load(self) -> None:
        try:
            if self.path.exists():
                data = json.loads(self.path.read_text(encoding="utf-8"))
                self.chunks = data.get("chunks", [])
                self.df = Counter(data.get("df", {}))
        except Exception:
            self.chunks, self.df = [], Counter()

    def _save(self) -> None:
        """Persiste el índice. Un fallo de disco no puede romper el chat.

        Si el disco está lleno o falta permiso, se registra y se continúa: el
        índice sigue vivo en memoria durante la sesión. Perder la persistencia
        es molesto; perder la petición del usuario, mucho peor.
        """
        if not self.persist:
            return
        self._dirty = True
        espera = flush_delay_s()
        if espera <= 0 or (self._timer is None and time.monotonic() - self._last_write > espera):
            self._write_now()                            # borde de subida: un guardado aislado se escribe al instante
        elif self._timer is None:
            # R9: ráfagas agrupadas (antes: 10 MB + fsync por CADA documento = 71 ms/doc): el primero se escribe, el resto tras `espera`,
            # en `flush()` y al apagar. Perder 1 s de indexado en un apagón brusco es recuperable (se reindexa).
            self._timer = threading.Timer(espera, self.flush)
            self._timer.daemon = True
            self._timer.start()

    def _write_now(self) -> None:
        try:
            from app.platform_support.fsutil import atomic_write_json  # CORE-04: temporal único + fsync
            atomic_write_json(self.path, {"chunks": self.chunks, "df": dict(self.df)}, ensure_ascii=False)
            self._dirty = False
        except OSError as exc:
            logger.warning(f"No se pudo guardar el índice RAG: {exc}")
        self._last_write = time.monotonic()

    def flush(self) -> None:
        """Vuelca a disco lo pendiente (idempotente). Llamar al terminar un lote y al apagar."""
        with _lock:
            t, self._timer = self._timer, None
            if t is not None:
                t.cancel()
            if self._dirty and self.persist:
                self._write_now()

    # ── indexado ──────────────────────────────────────────────────────────
    def add_document(self, doc_id: str, text: str, meta: dict | None = None) -> int:
        """Indexa (o re-indexa) un documento troceado. Devuelve nº de chunks."""
        with _lock:
            self._remove_doc_unlocked(doc_id)
            ids = self._doc_ids()
            self._lookup = None
            n = 0
            for i, ch in enumerate(chunk_text(text)):
                toks = _normalize(ch)
                if not toks:
                    continue
                tf = Counter(toks)
                for term in tf:
                    self.df[term] += 1
                self.chunks.append({
                    "id": f"{doc_id}#{i}", "doc_id": doc_id, "text": ch,
                    "meta": meta or {}, "len": len(toks), "tf": dict(tf),
                    "hits": 0,                       # veces recuperado
                    "added": time.time(),            # desempate para los no usados
                })
                n += 1
            if n:
                ids.add(doc_id)
                self._docs_mark = (id(self.chunks), len(self.chunks))
            self._prune_if_needed()
            self._save()
            return n

    def remove_document(self, doc_id: str) -> int:
        with _lock:
            n = self._remove_doc_unlocked(doc_id)
            self._save()
            return n

    def _doc_ids(self) -> set:
        """PERF-ARCH 2: conjunto de documentos presentes, memorizado y validado por (identidad, longitud) de la lista de fragmentos.
        Antes cada `add_document` recorría TODOS los fragmentos dos veces (borrar el anterior + contar documentos al podar): indexar
        N documentos era cuadrático (600 documentos en memoria ≈ 0,9 s solo en esos recorridos)."""
        marca = (id(self.chunks), len(self.chunks))
        if getattr(self, "_docs_mark", None) != marca:
            self._docs_set = {c["doc_id"] for c in self.chunks}
            self._docs_mark = marca
        return self._docs_set

    def _remove_doc_unlocked(self, doc_id: str) -> int:
        if doc_id not in self._doc_ids():
            return 0                                           # documento nuevo: nada que quitar (sin recorrido)
        old = [c for c in self.chunks if c["doc_id"] == doc_id]
        for c in old:
            for term in c["tf"]:
                self.df[term] -= 1
                if self.df[term] <= 0:
                    del self.df[term]
        self.chunks = [c for c in self.chunks if c["doc_id"] != doc_id]
        self._docs_mark = None
        self._lookup = None
        return len(old)

    # ── consulta ──────────────────────────────────────────────────────────

    def _prune_if_needed(self) -> int:
        """Descarta documentos si el índice supera el tope. Devuelve cuántos.

        Se ordena por uso: cuántas veces se ha recuperado cada documento y,
        para desempatar entre los nunca usados, cuál se indexó antes. Descartar
        por antigüedad a secas tiraría documentos de referencia que se
        consultan a diario solo por llevar tiempo indexados.
        """
        if not getattr(self, "_prune", True):
            return 0
        if len(self.chunks) <= _MAX_CHUNKS and (len(self.chunks) <= _MAX_DOCUMENTS or len(self._doc_ids()) <= _MAX_DOCUMENTS):
            return 0

        # Puntuación por documento: usos totales, y el más reciente como desempate
        puntos: dict[str, tuple[int, float]] = {}
        for c in self.chunks:
            usos, cuando = puntos.get(c["doc_id"], (0, 0.0))
            puntos[c["doc_id"]] = (usos + c.get("hits", 0),
                                   max(cuando, c.get("added", 0.0)))
        orden = sorted(puntos, key=lambda d: puntos[d])     # los peores primero

        descartados = 0
        ndocs = len(orden)                                  # PERF-ARCH 2: se descuenta al expulsar; antes se recontaba todo cada vuelta
        for doc_id in orden:
            if len(self.chunks) <= _MAX_CHUNKS and ndocs <= _MAX_DOCUMENTS:
                break
            self._remove_doc_unlocked(doc_id)
            descartados += 1
            ndocs -= 1
        if descartados:
            logger.info(f"Índice RAG podado: {descartados} documentos menos usados "
                        f"descartados (tope: {_MAX_DOCUMENTS} docs / {_MAX_CHUNKS} fragmentos)")
        return descartados

    def _candidates(self, terms):
        """Bajo el lock de lectura. Índice inverso acotado y orden original para desempates."""
        chunks = self.chunks
        n = len(chunks)
        if self._lookup is None or self._lookup[:2] != (id(chunks), n):
            length = sum(c["len"] for c in chunks)
            postings = None
            if n >= 64 and len(self.df) <= 30000 and sum(self.df.values()) <= 150000:
                postings = {}
                for pos, chunk in enumerate(chunks):
                    for word in chunk["tf"]:
                        postings.setdefault(word, []).append(pos)
            self._lookup = id(chunks), n, length / n, postings
        _, _, avgdl, postings = self._lookup
        if postings is None or sum(self.df[t] for t in terms) >= n // 2:
            return avgdl, chunks
        selected = set()
        for term in terms:
            selected.update(postings.get(term, ()))
        return avgdl, (chunks[pos] for pos in sorted(selected))

    def query(self, q: str, k: int = 4) -> list[dict]:
        """Top-k chunks por BM25. [{id, doc_id, text, meta, score}]

        AUD-013: la lectura toma el MISMO lock que las escrituras, así que N, avgdl, df y los fragmentos salen de una sola
        revisión del índice: una búsqueda concurrente con borrado/reindexado no mezcla estados ni devuelve un documento ya
        borrado. La entrada y el top-k están acotados y el top-k no ordena todos los candidatos (heapq)."""
        import heapq
        q_terms = _normalize((q or "")[:_MAX_QUERY_CHARS])[:_MAX_QUERY_TERMS]
        k = max(1, min(int(k or 1), _MAX_K))
        if not q_terms:
            return []
        with _lock:
            if not self.chunks:
                return []
            N = len(self.chunks)
            q_terms = [term for term in q_terms if term in self.df]
            if not q_terms:
                return []
            avgdl, candidates = self._candidates(set(q_terms))
            idfs = {t: _idf(N, self.df[t]) for t in set(q_terms)}
            scored = []
            for c in candidates:
                s = 0.0
                for term in q_terms:
                    f = c["tf"].get(term, 0)
                    if not f:
                        continue
                    s += term_score(idfs[term], f, c["len"], avgdl, _K1, _B)
                if s > 0:
                    scored.append((s, c))
            top = heapq.nlargest(k, scored, key=lambda x: x[0])
            # Registrar el uso: es lo que permite podar por relevancia real en vez de por antigüedad. No se persiste en
            # cada consulta (sería una escritura por búsqueda); se guarda con el siguiente cambio del índice.
            for _, c in top:
                c["hits"] = c.get("hits", 0) + 1
            return [{**c, "score": round(sc, 3)} for sc, c in top]

    def stats(self) -> dict:
        return {"chunks": len(self.chunks),
                "documents": len({c["doc_id"] for c in self.chunks}),
                "terms": len(self.df)}
