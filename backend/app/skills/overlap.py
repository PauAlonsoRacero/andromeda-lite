"""skills/overlap.py — `andromeda skill overlap`: skills que se pisan al enrutar (1.2).

Tres señales, todas locales y deterministas salvo la última:
  · `vocabulario`: coseno TF-IDF sobre nombre, descripción y disparadores, con las MISMAS raíces y palabras vacías que el router.
  · `disparadores`: Jaccard de las raíces de activación. Es la señal que de verdad decide la activación.
  · `semantica` (opcional, `embed`): coseno de embeddings del Ollama local. Detecta sinónimos que el vocabulario no ve.
Una pareja es `error` si supera el umbral alto y ninguna de las dos remite a la otra; si una nombra a la otra (en «Cuándo no usarla» o
en el resto del cuerpo) el límite está escrito y baja a `aviso`. Los umbrales se declaran aquí; no son una medida de calidad.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Callable, Iterable

VOCAB_WARN, VOCAB_ERROR = 0.34, 0.70
TRIG_WARN, TRIG_ERROR = 0.28, 0.60
SEM_WARN, SEM_ERROR = 0.85, 0.93


def _words(text: str) -> list[str]:
    from app.rag.bm25 import _normalize
    from app.skills.loader import _STOPWORDS, _stem
    return [_stem(w) for w in _normalize(text or "") if w not in _STOPWORDS]


def _vectors(skills: list) -> dict[str, dict[str, float]]:
    tf = {s.id: Counter(_words(f"{s.name} {s.description} {s.triggers}")) for s in skills}
    df = Counter(w for c in tf.values() for w in c)
    n = len(skills)
    out = {}
    for sid, c in tf.items():
        v = {w: (1 + math.log(k)) * math.log((1 + n) / (1 + df[w])) for w, k in c.items()}
        norm = math.sqrt(sum(x * x for x in v.values())) or 1.0
        out[sid] = {w: x / norm for w, x in v.items()}
    return out


def _cos(a: Iterable[float], b: Iterable[float]) -> float:
    a, b = list(a), list(b)
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(x * x for x in b))
    return sum(x * y for x, y in zip(a, b, strict=True)) / (na * nb) if na and nb else 0.0


def _names(a, b) -> bool:
    """¿El texto de `a` remite a `b` por su id?"""
    corto = b.id.split(":")[-1]
    return re.search(rf"(?<![\w-]){re.escape(corto)}(?![\w-])", f"{a.description}\n{a.body}\n{' '.join(a.non_triggers)}") is not None


def analyze(skills: Iterable, *, embed: Callable[[list[str]], list[list[float]]] | None = None) -> dict:
    """{"skills": n, "pairs": [{a, b, vocabulario, disparadores, semantica, compartidos, delimitadas, nivel}], "errors", "warnings"}.
    Los comandos (/nombre) no se comparan: nunca se activan solos."""
    lst = sorted((s for s in skills if s.metadata.get("andromeda-kind") != "command"), key=lambda s: s.id)
    vec = _vectors(lst)
    trig = {s.id: set(_words(s.triggers)) for s in lst}
    sem: dict[str, list[float]] = {}
    if embed is not None and lst:
        vs = embed([f"{s.name}. {s.description} {s.triggers}" for s in lst])
        if len(vs) != len(lst):
            raise ValueError("el modelo de embeddings no devolvió un vector por skill")
        sem = {s.id: v for s, v in zip(lst, vs, strict=True)}
    pares = []
    for i, a in enumerate(lst):
        for b in lst[i + 1:]:
            va, vb = vec[a.id], vec[b.id]
            voc = sum(x * vb[w] for w, x in va.items() if w in vb)
            comunes = trig[a.id] & trig[b.id]
            jac = len(comunes) / len(trig[a.id] | trig[b.id]) if comunes else 0.0
            se = _cos(sem[a.id], sem[b.id]) if sem else None
            alto = voc >= VOCAB_ERROR or jac >= TRIG_ERROR or (se is not None and se >= SEM_ERROR)
            medio = voc >= VOCAB_WARN or jac >= TRIG_WARN or (se is not None and se >= SEM_WARN)
            if not (alto or medio):
                continue
            delim = _names(a, b) or _names(b, a)
            pares.append({"a": a.id, "b": b.id, "vocabulario": round(voc, 3), "disparadores": round(jac, 3),
                          "semantica": None if se is None else round(se, 3), "compartidos": sorted(comunes)[:12], "delimitadas": delim,
                          "nivel": "error" if alto and not delim else "aviso"})
    pares.sort(key=lambda p: (p["nivel"] != "error", -max(p["vocabulario"], p["disparadores"], p["semantica"] or 0)))
    return {"skills": len(lst), "pairs": pares, "errors": sum(p["nivel"] == "error" for p in pares),
            "warnings": sum(p["nivel"] == "aviso" for p in pares)}


def ollama_embedder(model: str, base: str | None = None, timeout: float = 120.0) -> Callable[[list[str]], list[list[float]]]:
    """Embeddings del Ollama local (/api/embed). Solo loopback: las descripciones de tus skills no salen del equipo."""
    from urllib.parse import urlsplit

    from app.ollama_resolver import ollama_url
    base = base or ollama_url()
    if (urlsplit(base).hostname or "") not in ("localhost", "127.0.0.1", "::1"):
        raise ValueError("el análisis semántico solo usa un Ollama local")

    def run(texts: list[str]) -> list[list[float]]:
        import httpx
        r = httpx.post(f"{base.rstrip('/')}/api/embed", json={"model": model, "input": texts}, timeout=timeout)
        r.raise_for_status()
        return r.json().get("embeddings") or []
    return run
