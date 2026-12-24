"""project_rag.py — recuperación híbrida para proyectos (§4.3-10).

Si el proyecto cabe entero en el presupuesto NO se usa RAG (build_context lo incluye). Si no cabe:
  · troceado por estructura (títulos Markdown, def/class/function), tope de ~1.200 caracteres por fragmento;
  · BM25 (con raíces de palabra, memory.ranking) + coseno de embeddings, fusionados con RRF;
  · tope pequeño de fragmentos por contexto.
Los vectores de los fragmentos se guardan en una caché SQLite (clave: huella del texto + esquema del modelo) y se calculan
de forma PROGRESIVA (máx. `MAX_NEW_EMBEDS` nuevos por consulta, empezando por los mejores léxicamente): un proyecto grande
no bloquea la primera pregunta; sin Ollama/embeddings el resultado es BM25 puro. NO hay «contexto por fragmento» generado
por el modelo. Reranking léxico opcional (`hybrid_rank(rerank=True)`, core/rerank.py): apagado por defecto porque en el
conjunto dorado (tests/test_search_golden_14.py) no mejora hit@5 ni MRR.
"""
from __future__ import annotations

import hashlib
import math
import re
import sqlite3
import threading
from dataclasses import dataclass
from pathlib import Path

from app.memory import embeddings as emb
from app.memory import ranking as rk

MAX_CHUNK_CHARS = 1200
MAX_FRAGMENTS = 8
MAX_NEW_EMBEDS = 96
COSINE_MIN = 0.45          # un fragmento sin coincidencia léxica sólo entra si el coseno es claro

_HEAD = re.compile(r"^(#{1,4}\s+\S.*)$")
_CODE = re.compile(r"^(?:async\s+def|def|class|function|export\s+(?:default\s+)?(?:async\s+)?(?:function|class|const)|"
                   r"(?:pub\s+)?fn|func)\s")


@dataclass
class Chunk:
    path: str
    title: str
    text: str
    start: int               # línea inicial (1-based)
    end: int
    # AND-17: cita comprobable. `doc_id` estable por ruta, `version` = huella del contenido completo del documento, y
    # desplazamientos de caracteres [char_start, char_end) en ese texto (-1 = desconocido). Con valores por defecto: lo antiguo sigue valiendo.
    doc_id: str = ""
    version: str = ""
    char_start: int = -1
    char_end: int = -1

    @property
    def sha(self) -> str:
        return hashlib.sha1(f"{self.path}\n{self.text}".encode(), usedforsecurity=False).hexdigest()

    def label(self) -> str:
        return f"«{self.path}» {self.title} (líneas {self.start}-{self.end})".replace("  ", " ")


def doc_id_of(path: str) -> str:
    return "doc-" + hashlib.sha1((path or "").encode("utf-8"), usedforsecurity=False).hexdigest()[:12]


def doc_version_of(text: str) -> str:
    return hashlib.sha1((text or "").encode("utf-8", "replace"), usedforsecurity=False).hexdigest()[:12]


def split_chunks(path: str, text: str) -> list[Chunk]:
    """Trocea por estructura; lo que no tiene estructura se parte por párrafos/líneas hasta MAX_CHUNK_CHARS."""
    out = _split_chunks(path, text)
    crudas = (text or "").splitlines(keepends=True)
    inicio, pos = [], 0
    for ln in crudas:                                   # desplazamiento de cada línea en el texto original
        inicio.append(pos)
        pos += len(ln)
    fin = [i + len(ln.rstrip("\r\n")) if ln.endswith(("\n", "\r")) else i + len(ln) for i, ln in zip(inicio, crudas, strict=True)]
    did, ver = doc_id_of(path), doc_version_of(text)
    for c in out:
        c.doc_id, c.version = did, ver
        if 1 <= c.start <= c.end <= len(crudas):
            c.char_start, c.char_end = inicio[c.start - 1], fin[c.end - 1]
    return out


def _split_chunks(path: str, text: str) -> list[Chunk]:
    lineas = (text or "").splitlines()
    es_md = path.lower().endswith((".md", ".markdown", ".txt", ".rst"))
    cortes = [0]
    for i, ln in enumerate(lineas):
        if i and ((es_md and _HEAD.match(ln)) or (not es_md and _CODE.match(ln))):
            cortes.append(i)
    cortes.append(len(lineas))
    out: list[Chunk] = []
    for a, b in zip(cortes, cortes[1:], strict=False):
        if a >= b:
            continue
        bloque = lineas[a:b]
        titulo = bloque[0].strip().lstrip("#").strip()[:70] if bloque and (bloque[0].strip()) else ""
        buf: list[str] = []
        ini = a
        for j, ln in enumerate(bloque):
            if buf and sum(len(x) + 1 for x in buf) + len(ln) > MAX_CHUNK_CHARS:
                out.append(Chunk(path, f"§ {titulo}" if titulo else "", "\n".join(buf), ini + 1, a + j))
                buf, ini = [], a + j
            buf.append(ln[:MAX_CHUNK_CHARS])
        cuerpo = "\n".join(buf).strip()
        if cuerpo:
            out.append(Chunk(path, f"§ {titulo}" if titulo else "", "\n".join(buf), ini + 1, b))
    return [c for c in out if c.text.strip()]


def _cos(q, v) -> float | None:
    """Coseno solo si ambos vectores tienen la misma dimensión y el resultado es finito (NaN/inf nunca entran al ranking)."""
    if v is None or len(v) != len(q):
        return None
    c = emb.dot(q, v)
    return c if math.isfinite(c) else None


def _finite(v) -> bool:
    return v is not None and len(v) > 0 and math.isfinite(sum(v))


def lexical_rank(chunks: list[Chunk], query: str, *, index=None) -> list[tuple[int, float]]:
    """[(índice, puntuación BM25)] de mayor a menor, sólo con coincidencia (>0). El nombre del archivo también cuenta."""
    if not chunks:
        return []
    q = rk.content_terms(query)
    if not q:
        return []
    bm = index if index is not None else rk.BM25([f"{c.path} {c.title} {c.text}" for c in chunks])
    sc = bm.score(q)
    return sorted(((i, s) for i, s in enumerate(sc) if s > 0), key=lambda x: -x[1])


def hybrid_rank(chunks: list[Chunk], query: str, qvec=None, vecs: list | None = None, k: int = MAX_FRAGMENTS,
                rerank: bool = False) -> list[int]:
    """Índices de los mejores fragmentos: BM25 ⊕ coseno con RRF. Sin vectores es BM25 puro."""
    if k <= 0:
        return []
    lex = lexical_rank(chunks, query)
    listas = [[i for i, _ in lex]]
    coseno: dict[int, float] = {}
    if qvec is not None and vecs:
        for i, v in enumerate(vecs):
            c = _cos(qvec, v)
            if c is not None:
                coseno[i] = c
        sem = sorted(((i, s) for i, s in coseno.items() if s >= COSINE_MIN), key=lambda x: -x[1])
        listas.append([i for i, _ in sem])
    fus = rk.rrf([x for x in listas if x])
    lexset = {i for i, _ in lex}
    ranked = sorted(fus, key=lambda i: -fus[i])
    res = [i for i in ranked if i in lexset or coseno.get(i, 0) >= COSINE_MIN]
    if rerank:                       # opt-in: reordenación léxica sin modelo (core/rerank.py); neutra en el conjunto dorado
        from app.memory.rerank import rerank as _rr
        res = _rr(query, [f"{c.path} {c.title} {c.text}" for c in chunks], res)
    return res[:k]


# ── caché de vectores ───────────────────────────────────────────────────────
# V2-MEM-02 / DECISIONES-maestro-ver4.2: los vectores se guardan POR PROYECTO (`pid`) y se purgan al borrar el proyecto o un archivo
# (revocar). La tabla antigua `chunk_vecs` (clave global sha+esquema, sin dueño) se elimina: es una caché regenerable y, al no tener
# proyecto, no se podía purgar ni aislar.
class VectorCache:
    def __init__(self, path: str | Path):
        from app.core.db import open_db
        self._db = open_db(path, check_same_thread=False)
        self._lock = threading.RLock()
        with self._lock:
            self._db.execute("DROP TABLE IF EXISTS chunk_vecs")
            self._db.execute("CREATE TABLE IF NOT EXISTS chunk_vecs_p (pid TEXT NOT NULL, sha TEXT NOT NULL, scheme TEXT NOT NULL, "
                             "vec BLOB NOT NULL, PRIMARY KEY (pid, sha, scheme))")
            self._db.commit()

    def get_many(self, shas: list[str], scheme: str, pid: str = "") -> dict[str, object]:
        out: dict[str, object] = {}
        with self._lock:
            for i in range(0, len(shas), 500):
                parte = shas[i:i + 500]
                q = ",".join("?" * len(parte))
                for sha, blob in self._db.execute(f"SELECT sha, vec FROM chunk_vecs_p WHERE pid=? AND scheme=? AND sha IN ({q})",   # noqa: S608  # nosec B608 — solo interpola constantes internas; los valores van como parámetros
                                                  [pid, scheme, *parte]):
                    v = emb.unpack(blob)
                    if v is not None:
                        out[sha] = v
        return out

    def put_many(self, items: list[tuple[str, str, bytes]], pid: str = "") -> None:
        with self._lock:
            self._db.executemany("INSERT OR REPLACE INTO chunk_vecs_p (pid, sha, scheme, vec) VALUES (?,?,?,?)",
                                 [(pid, sha, scheme, blob) for sha, scheme, blob in items])
            self._db.commit()

    def schemes(self, pid: str = "") -> dict[str, int]:
        """NEW-80: esquemas de vector guardados para `pid` y cuántos fragmentos tiene cada uno (solo lectura)."""
        with self._lock:
            return {sc: n for sc, n in self._db.execute("SELECT scheme, COUNT(*) FROM chunk_vecs_p WHERE pid=? GROUP BY scheme", (pid,))}

    def purge_project(self, pid: str) -> int:
        """Borra todos los vectores del proyecto (proyecto o archivo eliminado/revocado). Idempotente. Devuelve cuántos."""
        with self._lock:
            n = self._db.execute("DELETE FROM chunk_vecs_p WHERE pid=?", (pid,)).rowcount
            self._db.commit()
        return n

    def count(self, pid: str | None = None) -> int:
        with self._lock:
            if pid is None:
                return self._db.execute("SELECT COUNT(*) FROM chunk_vecs_p").fetchone()[0]
            return self._db.execute("SELECT COUNT(*) FROM chunk_vecs_p WHERE pid=?", (pid,)).fetchone()[0]

    def close(self) -> None:
        try:
            self._db.close()
        except sqlite3.Error:
            pass


_CACHES: dict[str, VectorCache] = {}
_CACHES_LOCK = threading.Lock()


def cache_for(base) -> VectorCache:
    """La caché única de la carpeta de datos `base` (`project_vectors.db`)."""
    ruta = str(Path(base) / "project_vectors.db")
    with _CACHES_LOCK:
        if ruta not in _CACHES:
            Path(ruta).parent.mkdir(parents=True, exist_ok=True)
            _CACHES[ruta] = VectorCache(ruta)
        return _CACHES[ruta]


def purge_project_vectors(base, pid: str) -> int:
    """Purga los vectores de `pid` si existe la caché (no la crea). Nunca lanza: borrar un archivo no puede fallar por la caché."""
    ruta = str(Path(base) / "project_vectors.db")
    try:
        with _CACHES_LOCK:
            c = _CACHES.get(ruta)
        if c is None:
            if not Path(ruta).exists():
                return 0
            c = cache_for(base)
        return c.purge_project(pid)
    except (sqlite3.Error, OSError):
        return 0


async def rank_with_embeddings(chunks: list[Chunk], query: str, client: emb.EmbedClient, cache: VectorCache,
                               k: int = MAX_FRAGMENTS, rerank_chat=None, pid: str = "") -> tuple[list[int], dict]:
    """Ranking híbrido. Devuelve (índices, info). Si no hay embeddings, BM25 puro (info['embeddings']=False)."""
    info = {"embeddings": False, "cached": 0, "new": 0, "chunks": len(chunks)}
    if not chunks or not client.available():
        info["fallback"] = "embeddings_no_disponibles" if chunks else "sin_fragmentos"
        return hybrid_rank(chunks, query, k=k), info
    qv = await client.embed_one(query, "query")
    if qv is None or not _finite(qv):                  # BM25 puro, con el motivo a la vista (no un fallo silencioso)
        info["fallback"] = "consulta_sin_vector" if qv is None else "consulta_no_finita"
        return hybrid_rank(chunks, query, k=k), info
    scheme = emb.scheme_for(client.model, len(qv))
    en_cache = cache.get_many([c.sha for c in chunks], scheme, pid)
    vecs: list = [en_cache.get(c.sha) for c in chunks]
    info["cached"] = len(en_cache)
    # los que faltan: primero los mejores léxicamente, luego el resto, con tope por consulta
    orden = [i for i, _ in lexical_rank(chunks, query)] + list(range(len(chunks)))
    faltan, vistos = [], set()
    for i in orden:
        if vecs[i] is None and i not in vistos:
            vistos.add(i)
            faltan.append(i)
        if len(faltan) >= MAX_NEW_EMBEDS:
            break
    if faltan:
        nuevos = await client.embed_batch([chunks[i].text for i in faltan], "document")
        guardar = []
        for i, v in zip(faltan, nuevos, strict=True):
            if _finite(v) and len(v) == len(qv):
                vecs[i] = v
                guardar.append((chunks[i].sha, scheme, emb.pack(v)))
        if guardar:
            cache.put_many(guardar, pid)
        info["new"] = len(guardar)
    info["embeddings"] = True
    idx = hybrid_rank(chunks, query, qv, vecs, max(k, 20) if rerank_chat else k)     # con reranker hay más candidatos que mostrar
    return (await _model_rerank(chunks, query, idx, rerank_chat, info))[:k], info


async def _model_rerank(chunks, query, idx, rerank_chat, info) -> list[int]:
    """Paso opcional con modelo (core/model_rerank.py). Sin `rerank_chat` no hace nada."""
    if rerank_chat is None or len(idx) < 2:
        return idx
    from app.core.model_rerank import model_rerank
    nuevo, rinfo = await model_rerank(rerank_chat, query, [f"{c.path} {c.title} {c.text}" for c in chunks], idx)
    info["rerank"] = rinfo
    return nuevo


SHORT_CHUNK = 300


def with_neighbors(chunks: list[Chunk], idx: list[int], k: int = MAX_FRAGMENTS) -> list[int]:
    """§4.17-7: si el fragmento recuperado es corto, se añade el anterior y el siguiente del MISMO archivo (contexto vecino).
    Mantiene el orden de relevancia: cada vecino va justo tras su fragmento, sin repetidos, y respeta el tope `k`."""
    out: list[int] = []
    for i in idx:
        for j in ([i - 1, i, i + 1] if len(chunks[i].text) < SHORT_CHUNK else [i]):
            if 0 <= j < len(chunks) and chunks[j].path == chunks[i].path and j not in out:
                out.append(j)
    return out[:max(k, len(idx))] if len(out) <= 2 * k else out[:2 * k]
