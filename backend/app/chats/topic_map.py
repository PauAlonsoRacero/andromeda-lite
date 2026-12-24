"""NEW-80 — mapa de temas OPCIONAL sobre el índice que YA existe (memoria + documentos del proyecto). Solo lectura.

- Fuentes: hechos activos del almacén de memoria (`SemanticMemoryStore`, con su ámbito) y fragmentos de los archivos del proyecto
  (`projects.project_chunks`, los mismos del RAG). Sin proyecto: memoria global + documentos del índice BM25 global.
- No cruza proyectos: con proyecto solo entran sus archivos y los recuerdos de ámbito `project:<id>`; sin proyecto, solo lo global.
- Agrupación determinista (k-means esférico con inicio «el más lejano» en orden fijo de claves): con los embeddings ya
  guardados si TODOS los elementos tienen vector del mismo esquema (no se calcula ninguno nuevo: sin red ni coste) y, si no,
  con vectores TF-IDF de términos (mismas raíces y stopwords que la memoria). Etiquetas = términos más característicos del tema.
- Recalculo incremental y cacheado EN MEMORIA del proceso (nada en disco: las etiquetas salen del contenido): si el conjunto no
  cambió se devuelve la caché; si cambió poco (≤ 25 %), los nuevos se asignan al tema más cercano y los borrados desaparecen; si
  cambió mucho, se recalcula entero. Un elemento borrado nunca aparece: los elementos se leen del índice en cada llamada.
- Sin base de datos nueva ni dependencias nuevas. De la memoria solo se devuelven id y categoría, nunca su texto.
"""
from __future__ import annotations

import hashlib
import math
import threading
import time
from collections import Counter, OrderedDict
from dataclasses import dataclass, field

MAX_ITEMS = 600
MAX_TOPICS = 12
MAX_VEC_ITEMS = 300               # embeddings densos en Python puro: por encima, términos (más barato)
ITERS = 8
LABEL_TERMS = 5
MAX_MEMBERS = 20
CENTROID_TERMS = 200
INCREMENTAL_MAX_CHANGE = 0.25
RELATED_MIN = 0.12
_CACHE_MAX = 32


@dataclass
class Item:
    key: str                       # mem:<id> | doc:<ruta>#<línea> | rag:<id>
    kind: str                      # memoria | proyecto | documento
    ref: str
    title: str
    text_sha: str
    terms: Counter = field(default_factory=Counter)
    surface: dict = field(default_factory=dict)       # raíz → palabra más frecuente (para etiquetas legibles)
    vec: object | None = None
    scheme: str | None = None


def _terms(text: str) -> tuple[Counter, dict]:
    from app.memory import ranking as rk
    c: Counter = Counter()
    surf: dict[str, Counter] = {}
    for w in rk.tokens(text or ""):
        if w in rk._STOP or len(w) < 3 or w.isdigit():
            continue
        s = rk.stem(w)
        c[s] += 1
        surf.setdefault(s, Counter())[w] += 1
    return c, {s: cc.most_common(1)[0][0] for s, cc in surf.items()}


def _sha(text: str) -> str:
    return hashlib.sha1((text or "").encode(), usedforsecurity=False).hexdigest()[:16]


def make_item(key: str, kind: str, ref: str, title: str, text: str, vec=None, scheme: str | None = None) -> Item:
    t, s = _terms(text)
    return Item(key=key, kind=kind, ref=ref, title=title, text_sha=_sha(text), terms=t, surface=s, vec=vec, scheme=scheme)


# ── fuentes (todas leen el índice existente) ─────────────────────────────────
def memory_items(store, scope: str) -> list[Item]:
    """Hechos activos de ESE ámbito exacto (`global` o `project:<id>`). Lee la copia interna del almacén (sin consultas nuevas)."""
    if store is None or not hasattr(store, "_load"):
        return []
    rows = store._load()["rows"]
    return [make_item(f"mem:{r.id}", "memoria", r.id, f"memoria · {r.category or 'general'}", r.content, r.vec, r.scheme)
            for r in rows if (r.scope or "global") == scope]


def project_items(pid: str, cache=None) -> list[Item]:
    from app.memory import projects
    chunks = projects.project_chunks(pid, "")
    vecs: dict = {}
    scheme = None
    if cache is not None and chunks:
        try:
            sc = cache.schemes(pid)
            scheme = max(sorted(sc), key=lambda k: sc[k]) if sc else None
            vecs = cache.get_many([c.sha for c in chunks], scheme, pid) if scheme else {}
        except Exception:                                  # noqa: BLE001 — sin caché de vectores: términos
            vecs, scheme = {}, None
    return [make_item(f"doc:{c.path}#{c.start}", "proyecto", c.path, f"{c.path} {c.title}".strip(), c.text,
                      vecs.get(c.sha), scheme if c.sha in vecs else None) for c in chunks]


def document_items(rag_index) -> list[Item]:
    chunks = list(getattr(rag_index, "chunks", None) or [])
    return [make_item(f"rag:{c.get('id')}", "documento", str(c.get("doc_id")), str(c.get("doc_id")), str(c.get("text") or ""))
            for c in chunks if c.get("id") is not None]


# ── vectores y agrupación ────────────────────────────────────────────────────
def _sdot(a: dict, b: dict) -> float:
    if len(a) > len(b):
        a, b = b, a
    return sum(v * b.get(k, 0.0) for k, v in a.items())


def _snorm(d: dict) -> dict:
    n = math.sqrt(sum(v * v for v in d.values())) or 1.0
    return {k: v / n for k, v in d.items()}


def _tfidf(items: list[Item]) -> tuple[list[dict], dict]:
    from app.core.bm25 import idf
    df: Counter = Counter()
    for it in items:
        df.update(it.terms.keys())
    n = len(items)
    w = {t: idf(n, f) for t, f in df.items()}
    return [_snorm({t: (1 + math.log(c)) * w[t] for t, c in it.terms.items()}) for it in items], w


def _dense(items: list[Item]) -> list[dict] | None:
    """Vectores guardados como dict índice→valor (mismo código que el disperso) si TODOS comparten esquema y dimensión."""
    if not items or len(items) > MAX_VEC_ITEMS or any(it.vec is None or not it.scheme for it in items):
        return None
    if len({it.scheme for it in items}) != 1 or len({len(it.vec) for it in items}) != 1:
        return None
    out = []
    for it in items:
        v = list(it.vec)
        if not all(math.isfinite(x) for x in v):
            return None
        out.append(_snorm({i: x for i, x in enumerate(v) if x}))
    return out


def _mean(vs: list[dict], prune: bool) -> dict:
    acc: dict = {}
    for v in vs:
        for k, x in v.items():
            acc[k] = acc.get(k, 0.0) + x
    if prune and len(acc) > CENTROID_TERMS:
        acc = dict(sorted(acc.items(), key=lambda kv: (-abs(kv[1]), str(kv[0])))[:CENTROID_TERMS])
    return _snorm(acc)


def n_topics(n: int) -> int:
    return 0 if n == 0 else 1 if n < 4 else max(2, min(MAX_TOPICS, round(math.sqrt(n / 2))))


def _nearest(v: dict, cents: list[dict]) -> int:
    best, bi = -2.0, 0
    for i, c in enumerate(cents):
        s = _sdot(v, c)
        if s > best + 1e-12:
            best, bi = s, i
    return bi


def kmeans(vecs: list[dict], k: int, prune: bool) -> list[int]:
    """Determinista: centro 0 = primer elemento (orden por huella); luego el más lejano de los ya elegidos (empate: el primero)."""
    if not vecs or k <= 0:
        return []
    cents = [vecs[0]]
    best = [_sdot(v, cents[0]) for v in vecs]
    while len(cents) < min(k, len(vecs)):
        j = min(range(len(vecs)), key=lambda i: (best[i], i))
        cents.append(vecs[j])
        best = [max(b, _sdot(v, vecs[j])) for b, v in zip(best, vecs, strict=True)]
    assign = [_nearest(v, cents) for v in vecs]
    for _ in range(ITERS):
        groups = [[vecs[i] for i, a in enumerate(assign) if a == c] for c in range(len(cents))]
        cents = [_mean(g, prune) if g else cents[c] for c, g in enumerate(groups)]
        nuevo = [_nearest(v, cents) for v in vecs]
        if nuevo == assign:
            break
        assign = nuevo
    return assign


# ── caché e incremental ──────────────────────────────────────────────────────
_cache: "OrderedDict[str, dict]" = OrderedDict()
_lock = threading.Lock()


def clear_cache() -> None:
    with _lock:
        _cache.clear()


def build(scope_key: str, items: list[Item]) -> dict:
    """Mapa del ámbito `scope_key` con los elementos dados (ya filtrados por ámbito). Determinista para la misma entrada."""
    items = sorted(items, key=lambda it: (it.text_sha, it.key))[:MAX_ITEMS]    # orden por contenido: mismo mapa aunque cambien los ids
    fps = {it.key: it.text_sha for it in items}
    dense = _dense(items)
    method = "embeddings" if dense is not None else "terminos"
    vecs = dense if dense is not None else _tfidf(items)[0]
    with _lock:
        prev = _cache.get(scope_key)
    recalc = "completo"
    if prev and prev["method"] == method and prev["fps"] == fps:
        with _lock:
            _cache.move_to_end(scope_key)
        return {**prev["result"], "recalculo": "cache"}
    assign: list[int] | None = None
    if prev and prev["method"] == method and items:
        viejos = {k for k, s in prev["fps"].items() if fps.get(k) == s}
        cambios = len(set(prev["fps"]) ^ set(fps)) + sum(1 for k in fps if k in prev["fps"] and prev["fps"][k] != fps[k])
        if cambios / max(len(fps), len(prev["fps"]), 1) <= INCREMENTAL_MAX_CHANGE and prev["assign"]:
            k0 = max(prev["assign"].values()) + 1
            grupos = [[vecs[i] for i, it in enumerate(items) if it.key in viejos and prev["assign"].get(it.key) == c] for c in range(k0)]
            cents = [_mean(g, method == "terminos") for g in grupos if g]
            if cents:
                idx = {c: j for j, c in enumerate(c for c, g in enumerate(grupos) if g)}
                assign = [idx[prev["assign"][it.key]] if it.key in viejos else _nearest(vecs[i], cents) for i, it in enumerate(items)]
                recalc = "incremental"
    if assign is None:
        assign = kmeans(vecs, n_topics(len(items)), prune=method == "terminos")
    result = _describe(items, vecs, assign, method)
    with _lock:
        _cache[scope_key] = {"method": method, "fps": fps, "assign": {it.key: a for it, a in zip(items, assign, strict=True)},
                             "result": result}
        _cache.move_to_end(scope_key)
        while len(_cache) > _CACHE_MAX:
            _cache.popitem(last=False)
    return {**result, "recalculo": recalc}


def _describe(items: list[Item], vecs: list[dict], assign: list[int], method: str) -> dict:
    from app.core.bm25 import idf
    df: Counter = Counter()
    for it in items:
        df.update(it.terms.keys())
    n = len(items)
    topics = []
    for c in sorted(set(assign)):
        mi = [i for i, a in enumerate(assign) if a == c]
        tf: Counter = Counter()
        surf: dict = {}
        for i in mi:
            tf.update(items[i].terms)
            for s, w in items[i].surface.items():
                surf.setdefault(s, w)
        score = {t: f * idf(n, df[t]) for t, f in tf.items() if df[t] < n or n == 1}
        label = [surf.get(t, t) for t, _ in sorted(score.items(), key=lambda kv: (-kv[1], kv[0]))[:LABEL_TERMS]]
        kinds = Counter(items[i].kind for i in mi)
        topics.append({"terms": label, "size": len(mi), "sources": dict(sorted(kinds.items())), "_c": _mean([vecs[i] for i in mi], method == "terminos"),
                       "members": [{"kind": items[i].kind, "ref": items[i].ref, "title": items[i].title} for i in mi[:MAX_MEMBERS]],
                       "_keys": [items[i].key for i in mi]})
    topics.sort(key=lambda t: (-t["size"], t["terms"]))
    for i, t in enumerate(topics):
        t["id"] = f"t{i + 1}"
    rel = []
    for i in range(len(topics)):
        for j in range(i + 1, len(topics)):
            s = _sdot(topics[i]["_c"], topics[j]["_c"])
            if s >= RELATED_MIN:
                rel.append({"a": topics[i]["id"], "b": topics[j]["id"], "similarity": round(s, 3)})
    rel.sort(key=lambda r: (-r["similarity"], r["a"], r["b"]))
    keys = {t["id"]: t.pop("_keys") for t in topics}
    for t in topics:
        t.pop("_c")
    return {"method": method, "items": n, "topics": topics, "related": rel[:MAX_TOPICS * 2], "generated_at": int(time.time()),
            "_keys": keys}


def public(result: dict) -> dict:
    """Lo que sale por la API (sin las claves internas)."""
    return {k: v for k, v in result.items() if not k.startswith("_")}


def topic_of(result: dict, key: str) -> list[str]:
    """Claves de los elementos del mismo tema que `key` (para la evaluación: ¿ayuda expandir con el tema?)."""
    for keys in (result.get("_keys") or {}).values():
        if key in keys:
            return list(keys)
    return []


def for_scope(*, store=None, project_id: str | None = None, rag_index=None, vector_cache=None) -> dict:
    """Mapa del proyecto (sus archivos + su memoria) o, sin proyecto, de lo global (memoria global + documentos)."""
    if project_id:
        items = project_items(project_id, vector_cache) + memory_items(store, f"project:{project_id}")
        key = f"project:{project_id}"
    else:
        items = memory_items(store, "global") + document_items(rag_index)
        key = "global"
    return build(key, items)
