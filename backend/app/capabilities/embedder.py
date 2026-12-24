"""embedder.py — AND-312: embebedor local COMPARTIDO y versionado (RAG, capacidades, ejemplares del enrutador).

· `Embedder` (protocolo): `key` (identidad completa del espacio), `embed_docs`, `embed_query`.
· `PrefixedEmbedder`: envuelve una función de lotes (Ollama) aplicando los prefijos de la ficha del modelo (`memory.embeddings`).
· `HashEmbedder`: determinista y sin modelo (pruebas y respaldo sin Ollama).
· `SharedEmbedder`: caché de vectores por documento y contador de cargas; la carga del modelo ocurre una vez.
· `VersionedIndex`: guarda la identidad del embebedor; si cambia, SOLO ese índice se invalida y se reconstruye (nunca se mezclan vectores).
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import threading
from pathlib import Path
from typing import Callable, Protocol, Sequence

from app.platform_support.fsutil import atomic_write_text
from app.memory import embeddings as _emb

PROFILES: dict[str, str] = {            # perfil → modelo preferido; se elige por MEDICIÓN con consultas en español (AND-328)
    "rapido_en": "nomic-embed-text",
    "calidad": "qwen3-embedding",
    "multilingue": "bge-m3",
}


class Embedder(Protocol):
    key: str

    def embed_docs(self, texts: Sequence[str]) -> list[list[float]]: ...
    def embed_query(self, text: str) -> list[float]: ...


def _norm(v: Sequence[float]) -> list[float]:
    n = math.sqrt(sum(x * x for x in v))
    return [x / n for x in v] if n else [0.0] * len(v)


_TOK = re.compile(r"[a-z0-9áéíóúüñ]+")


class HashEmbedder:
    """Bolsa de palabras hasheada (dim fija). No «entiende» nada: sirve para pruebas deterministas y como respaldo."""

    def __init__(self, dim: int = 256, name: str = "hash-v1"):
        self.dim, self.key = dim, f"{name}|{dim}"

    def _vec(self, text: str) -> list[float]:
        v = [0.0] * self.dim
        for w in _TOK.findall((text or "").lower()):
            h = int(hashlib.md5(w.encode(), usedforsecurity=False).hexdigest()[:8], 16)
            v[h % self.dim] += 1.0
        return _norm(v)

    def embed_docs(self, texts):
        return [self._vec(t) for t in texts]

    def embed_query(self, text):
        return self._vec(text)


class PrefixedEmbedder:
    """`embed_fn(lista de textos) → lista de vectores` (p. ej. EmbedClient.embed_batch síncrono) + prefijos de la ficha del modelo."""

    def __init__(self, embed_fn: Callable[[list[str]], list[list[float]]], model: str, dim: int, *, digest: str | None = None):
        self.fn, self.model, self.dim = embed_fn, model, int(dim)
        self.spec = _emb.spec_for(model)
        self.key = _emb.identity(model, dim, digest=digest)["key"]

    def embed_docs(self, texts):
        return [_norm(v) for v in self.fn([self.spec.doc_prefix + (t or "")[:2000] for t in texts])]

    def embed_query(self, text):
        return _norm(self.fn([self.spec.query_prefix + (text or "")[:2000]])[0])


class SharedEmbedder:
    """Un único punto de entrada: caché por (clave del espacio, hash del texto) y una sola carga del modelo."""

    def __init__(self, factory: Callable[[], Embedder]):
        self._factory, self._inner, self._lock = factory, None, threading.Lock()
        self.loads = 0
        self._cache: dict[tuple[str, str, str], list[float]] = {}
        self.calls = 0

    @property
    def inner(self) -> Embedder:
        with self._lock:
            if self._inner is None:
                self._inner = self._factory()
                self.loads += 1
            return self._inner

    @property
    def key(self) -> str:
        return self.inner.key

    def embed_docs(self, texts):
        inner = self.inner
        out: list[list[float] | None] = [None] * len(texts)
        falta = []
        for i, t in enumerate(texts):
            k = (inner.key, "d", hashlib.sha1((t or "").encode(), usedforsecurity=False).hexdigest())
            if k in self._cache:
                out[i] = self._cache[k]
            else:
                falta.append((i, k, t))
        if falta:
            self.calls += 1
            for (i, k, _), v in zip(falta, inner.embed_docs([t for _, _, t in falta]), strict=True):
                self._cache[k] = out[i] = v
        return out  # type: ignore[return-value]

    def embed_query(self, text):
        return self.inner.embed_query(text)

    def swap(self, factory: Callable[[], Embedder]) -> None:
        """Cambia de embebedor (otro modelo/perfil): la caché no se reutiliza porque la clave del espacio cambia."""
        with self._lock:
            self._factory, self._inner = factory, None


def choose_profile(profile: str, installed: list[str]) -> str | None:
    """Perfil → modelo instalado (el preferido del perfil; si falta, el primero de la prioridad global)."""
    pref = PROFILES.get(profile)
    if pref and any(_emb.base_name(n) == pref for n in installed):
        return next(n for n in installed if _emb.base_name(n) == pref)
    return _emb.choose_model(installed)


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=False)) if len(a) == len(b) else 0.0


class VersionedIndex:
    """Índice denso por documento con la identidad del embebedor. Varias filas por elemento (`id#i`) para el máximo bilingüe."""

    def __init__(self, name: str, path: str | Path | None = None):
        self.name, self.path = name, Path(path) if path else None
        self.embedder_key: str | None = None
        self.rows: dict[str, dict] = {}           # row_id → {"item","hash","vec"}
        self._load()

    def _load(self) -> None:
        if self.path and self.path.exists():
            try:
                d = json.loads(self.path.read_text(encoding="utf-8"))
                self.embedder_key, self.rows = d.get("embedder_key"), d.get("rows", {})
            except (OSError, ValueError):
                self.embedder_key, self.rows = None, {}

    def save(self) -> None:
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_text(self.path, json.dumps({"embedder_key": self.embedder_key, "rows": self.rows}))

    def sync(self, items: dict[str, tuple[str, list[str]]], embedder: Embedder) -> dict:
        """items: id → (hash, [textos]). Reindexa solo lo que cambió; si cambió el embebedor, reconstruye TODO este índice."""
        st = {"added": 0, "updated": 0, "removed": 0, "rebuilt": False}
        # Stage a generation separately. Partial batches never replace a usable index.
        st["rebuilt"] = self.embedder_key != embedder.key
        current = {} if st["rebuilt"] else self.rows
        groups = {}
        for rid, row in current.items():
            groups.setdefault(row["item"], []).append(rid)
        rows = {}
        pending = []
        st["removed"] = len(groups.keys() - items.keys())
        for item, (h, texts) in items.items():
            previous = groups.get(item, [])
            if len(previous) == len(texts) and all(current[r]["hash"] == h for r in previous):
                rows.update((rid, current[rid]) for rid in previous)
                continue
            st["updated" if previous else "added"] += 1
            pending.extend((f"{item}#{i}", item, h, text) for i, text in enumerate(texts))
        if not any(st.values()):
            return st
        for start in range(0, len(pending), 24):
            batch = pending[start:start+24]
            vectors = embedder.embed_docs([entry[3] for entry in batch])
            if len(vectors) != len(batch):
                raise ValueError("lote de embeddings incompleto")
            for (rid, item, h, _), v in zip(batch, vectors, strict=True):
                rows[rid] = {"item": item, "hash": h, "vec": v}
        self.rows, self.embedder_key = rows, embedder.key
        self.save()
        return st

    def search(self, qvec: Sequence[float], *, allowed: set[str] | None = None) -> dict[str, float]:
        """Coseno máximo por elemento (descripción ES, EN y cada ejemplo por separado)."""
        best: dict[str, float] = {}
        for r in self.rows.values():
            it = r["item"]
            if allowed is not None and it not in allowed:
                continue
            s = cosine(qvec, r["vec"])
            if s > best.get(it, -1.0):
                best[it] = s
        return best


class ClientEmbedder:
    """Puente SÍNCRONO a `memory.embeddings.EmbedClient` (async). Úsalo desde un hilo (`asyncio.to_thread`): las llamadas se
    ejecutan en el bucle principal con `run_coroutine_threadsafe`. El cliente ya aplica los prefijos de la ficha del modelo."""

    def __init__(self, client, loop, *, dim: int, timeout: float = 8.0):
        self.client, self.loop, self.timeout = client, loop, timeout
        self.key = _emb.identity(client.model, dim, digest=client.digest_of())["key"]
        self.errors = 0

    def _run(self, coro):
        import asyncio
        try:
            return asyncio.run_coroutine_threadsafe(coro, self.loop).result(self.timeout)
        except Exception:                                     # noqa: BLE001 — sin embeddings se degrada a solo BM25
            self.errors += 1
            raise

    def embed_docs(self, texts):
        out = self._run(self.client.embed_batch(list(texts), "document"))
        if any(v is None for v in out):
            raise RuntimeError("embeddings incompletos")
        return [_norm(list(v)) for v in out]

    def embed_query(self, text):
        v = self._run(self.client.embed_one(text, "query"))
        if v is None:
            raise RuntimeError("embedding vacío")
        return _norm(list(v))
