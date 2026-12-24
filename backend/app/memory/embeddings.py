"""
memory/embeddings.py — modelos de embeddings, lotes y vectores (§4.17-1, F12, F20, F54).

  · Tabla POR MODELO con prefijos de tarea, contexto y prioridad (nada de `if startswith("nomic")`).
  · Elección del modelo: el primero instalado de la lista de prioridad. No se cambia el predeterminado
    «a ojo»: la lista pone `nomic-embed-text` al final y el orden se valida con `eval/memory/run.py --mode ollama`
    en la máquina del usuario (en CI no hay Ollama).
  · `EmbedClient.embed_batch` usa `/api/embed` (varios textos por petición, vectores normalizados) y cae a
    `/api/embeddings` (uno por llamada) en servidores antiguos.
  · Vectores como BLOB float32 (4 bytes por valor, ≈ 3× menos que el JSON de 768 floats).
  · `scheme_for(modelo, dim)` identifica CÓMO se calculó un vector: modelo + dimensión + esquema de prefijos.
    Dos esquemas distintos nunca se comparan entre sí.

Los prefijos de las fichas de modelo están escritos de memoria sobre las fichas públicas; si un modelo nuevo no
está en la tabla se usa sin prefijos (seguro, aunque pierda algo de calidad).
"""
from __future__ import annotations

import logging
import math
import os
import threading
import time
import weakref
from array import array
from dataclasses import dataclass

import httpx

logger = logging.getLogger("andromeda.memory.embeddings")


@dataclass(frozen=True)
class ModelSpec:
    name: str                  # nombre base (sin :tag)
    query_prefix: str = ""
    doc_prefix: str = ""
    prefix_id: str = "none"    # entra en el esquema: si cambian los prefijos, hay que recalcular
    num_ctx: int = 2048        # contexto que se pide al modelo de embeddings (textos cortos)
    note: str = ""


# Orden = prioridad (el primero instalado gana). `nomic-embed-text` queda último: es el actual y el de respaldo.
PRIORITY: tuple[ModelSpec, ...] = (
    ModelSpec("qwen3-embedding", "Instruct: Given a web search query, retrieve relevant passages that answer the query\nQuery:", "",
              "qwen3-instruct-v1", 4096, "multilingüe, Apache 2.0"),
    ModelSpec("bge-m3", "", "", "none", 4096, "100+ idiomas"),
    ModelSpec("granite-embedding", "", "", "none", 2048, "12 idiomas, pequeño"),
    ModelSpec("nomic-embed-text-v2-moe", "search_query: ", "search_document: ", "nomic-prefix-v1", 2048, "multilingüe"),
    ModelSpec("snowflake-arctic-embed2", "query: ", "", "arctic-v1", 2048, "multilingüe"),
    ModelSpec("nomic-embed-text", "search_query: ", "search_document: ", "nomic-prefix-v1", 2048, "centrado en inglés; respaldo"),
)
FALLBACK = PRIORITY[-1]
# Cosenos mínimos MEDIDOS por modelo (23-dic: hechos personales es/ca/en con preguntas sin palabras en común, y un segundo juego para
# comprobar): (si además comparten una palabra, sin compartir ninguna). La escala cambia con el modelo: el 0,72 general no lo
# alcanzaba casi ninguna pregunta acertada. Un modelo sin medir usa los valores generales de store.py.
MEASURED_CUTOFFS: dict[str, tuple[float, float]] = {"qwen3-embedding:0.6b": (0.33, 0.45), "bge-m3": (0.50, 0.58)}
LEGACY_SCHEME_PREFIX = "nomic-prefix-v1"          # el EMBED_SCHEME de 1.1.x


def base_name(name: str) -> str:
    return (name or "").split(":", 1)[0].strip().lower()


def full_name(name: str) -> str:
    """Nombre con etiqueta, sin «:latest» (qwen3-embedding:0.6b ≠ qwen3-embedding:4b: dimensiones distintas)."""
    n = (name or "").strip().lower()
    return n[:-7] if n.endswith(":latest") else n


def spec_for(name: str) -> ModelSpec:
    """Ficha del modelo (por nombre base). Desconocido → sin prefijos."""
    b = base_name(name)
    for s in PRIORITY:
        if s.name == b:
            return s
    return ModelSpec(b or "desconocido")


def cutoffs(model: str, shared: float, semantic: float) -> tuple[float, float]:
    """Cosenos mínimos de este modelo; `shared` y `semantic` son los generales."""
    own = MEASURED_CUTOFFS.get(full_name(model))
    return (min(shared, own[0]), own[1]) if own else (shared, semantic)


def choose_model(installed: list[str], *, forced: str | None = None) -> str | None:
    """Primer modelo de la lista de prioridad que esté instalado. `forced` (env/ajustes) manda si está instalado."""
    nombres = {base_name(n): n for n in installed}
    if forced:
        if ":" in forced and full_name(forced) != base_name(forced):       # etiqueta pedida → ESA etiqueta, no otra del mismo modelo
            exacto = {full_name(n): n for n in installed}
            return exacto.get(full_name(forced))
        return nombres.get(base_name(forced)) or None
    for s in PRIORITY:
        if s.name in nombres:
            return nombres[s.name]
    return None


def scheme_for(model: str, dim: int) -> str:
    s = spec_for(model)
    return f"{full_name(model)}|{int(dim)}|{s.prefix_id}"


IDENTITY_PREPROCESS = "trunc2000"        # el cliente recorta cada texto a 2000 caracteres antes de enviarlo
IDENTITY_CHUNK = "fact"                  # memoria: un hecho breve = un vector (el RAG de proyecto trocea aparte, ver project_rag)


def identity(model: str, dim: int, *, digest: str | None = None, provider: str = "ollama", normalized: bool = True,
             preprocess: str = IDENTITY_PREPROCESS, chunk: str = IDENTITY_CHUNK) -> dict:
    """Identidad completa de un espacio de embeddings (V2-MEM-03): proveedor, modelo, digest, dimensión, prefijos,
    normalización, preproceso y troceado. Sin digest la identidad es DÉBIL (`weak`): el mismo nombre puede ser otro peso.
    `scheme_for` (el esquema persistido por fila) NO cambia: esto es la huella de diagnóstico y de detección de cambios."""
    sp = spec_for(model)
    d = {"provider": provider, "model": full_name(model), "digest": digest or None, "dim": int(dim), "prefix_id": sp.prefix_id,
         "normalized": bool(normalized), "preprocess": preprocess, "chunk": chunk}
    d["weak"] = d["digest"] is None
    d["key"] = "|".join(str(d[k]) for k in ("provider", "model", "digest", "dim", "prefix_id", "normalized", "preprocess", "chunk"))
    return d


# ── vectores ────────────────────────────────────────────────────────────────
def normalize(vec) -> array | None:
    """float32 de norma 1. Vacío → None; todo ceros → ceros."""
    if vec is None or len(vec) == 0:
        return None
    a = array("f", vec)
    n = math.sqrt(math.sumprod(a, a)) if hasattr(math, "sumprod") else math.sqrt(sum(x * x for x in a))
    if not math.isfinite(n):
        return None                    # NaN/infinitos: un vector así envenena cualquier coseno; se trata como «sin vector»
    if n == 0:
        return a
    return array("f", (x / n for x in a))


def pack(vec) -> bytes:
    a = normalize(vec)
    return b"" if a is None else a.tobytes()


def unpack(blob: bytes | None) -> array | None:
    if not blob:
        return None
    if len(blob) % 4:
        return None                    # BLOB truncado/corrupto: se ignora, no se rompe la búsqueda
    a = array("f")
    a.frombytes(bytes(blob))
    if not math.isfinite(sum(a)):      # cualquier NaN/inf hace no finita la suma (sin recorrer valor a valor)
        return None
    return a


def dot(a: array, b: array) -> float:
    if len(a) != len(b):
        return 0.0
    return math.sumprod(a, b) if hasattr(math, "sumprod") else sum(x * y for x, y in zip(a, b, strict=True))


def truncate_dim(vec, dim: int) -> array | None:
    """Matryoshka: recorta a `dim` dimensiones y renormaliza (sólo si la eval no empeora)."""
    if vec is None or len(vec) < dim:
        return normalize(vec)
    return normalize(list(vec)[:dim])


# ── cliente ─────────────────────────────────────────────────────────────────
# Uno por bucle de eventos. Antes había UNO global: una herramienta del agente que corre en un hilo con su propio bucle
# (asyncio.run) lo sustituía, el bucle principal creaba otro en la siguiente llamada (y así sucesivamente), dejando clientes
# con sockets abiertos y, entre la asignación y el `return` de otro hilo, podía devolver el cliente de OTRO bucle.
_clientes: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()
_clientes_lock = threading.Lock()


def _http() -> httpx.AsyncClient:
    import asyncio
    loop = asyncio.get_running_loop()
    with _clientes_lock:
        c = _clientes.get(loop)
        if c is None or c.is_closed:
            c = _clientes[loop] = httpx.AsyncClient(trust_env=False)
    return c


class EmbedClient:
    """Habla con /api/embed de Ollama. Con circuito abierto si el modelo falta (5 min) o Ollama está apagado (30 s)."""

    def __init__(self, url: str, model: str = "nomic-embed-text"):
        self.url, self.model = url.rstrip("/"), model
        self._off_until = 0.0
        self.batch_supported: bool | None = None          # None = aún no se sabe
        self.last_error: str | None = None                # último fallo visible para el usuario (se borra al funcionar)
        self.last_ok: float = 0.0
        self.dim: int | None = None
        self.digests: dict[str, str] = {}                 # nombre completo → digest que informó /api/tags (puede faltar)
        self.truncated_inputs = 0                         # textos recortados por el preproceso (visible en el estado)

    def _fail(self, msg: str) -> None:
        self.last_error = msg
        try:
            from app.observability import diagnostics
            diagnostics.log("memoria", f"embeddings ({self.model}): {msg}", level="warning")
        except Exception:                                 # noqa: BLE001
            pass

    def _ok(self, vecs) -> None:
        self.last_error, self.last_ok = None, time.time()
        for v in vecs:
            if v is not None:
                self.dim = len(v)
                break

    @property
    def spec(self) -> ModelSpec:
        return spec_for(self.model)

    def available(self) -> bool:
        return time.monotonic() >= self._off_until

    def _text(self, text: str, kind: str) -> str:
        s = self.spec
        if len(text or "") > 2000:
            self.truncated_inputs += 1
        return (s.query_prefix if kind == "query" else s.doc_prefix) + (text or "")[:2000]

    def digest_of(self, name: str | None = None) -> str | None:
        n = full_name(name or self.model)
        return next((d for k, d in self.digests.items() if full_name(k) == n and d), None)

    async def list_installed(self) -> list[str]:
        try:
            r = await _http().get(f"{self.url}/api/tags", timeout=5.0)
            r.raise_for_status()
            modelos = r.json().get("models", [])
            self.digests = {m.get("name", ""): str(m.get("digest") or "") for m in modelos if m.get("digest")}
            return [m.get("name", "") for m in modelos]
        except Exception as exc:                          # noqa: BLE001
            logger.debug("no se pudo listar modelos: %s", exc)
            return []

    async def embed_batch(self, texts: list[str], kind: str = "document") -> list[array | None]:
        """Un vector (normalizado, float32) por texto, o None donde falle. Una sola petición cuando el servidor lo permite."""
        if not texts:
            return []
        if not self.available():
            return [None] * len(texts)
        keep = os.environ.get("ANDROMEDA_KEEP_ALIVE") or "30m"
        if self.batch_supported is not False:
            try:
                r = await _http().post(
                    f"{self.url}/api/embed",
                    json={"model": self.model, "input": [self._text(t, kind) for t in texts], "truncate": True,
                          "keep_alive": keep, "options": {"num_ctx": self.spec.num_ctx}},
                    timeout=60.0)
                if r.status_code == 404:
                    cuerpo = (getattr(r, "text", "") or "").lower()
                    if "model" in cuerpo and "not found" in cuerpo:
                        self._off_until = time.monotonic() + 300
                        self._fail(f"modelo no instalado (ollama pull {self.model})")
                        logger.info("modelo de embeddings %s no instalado; memoria por palabras 5 min", self.model)
                        return [None] * len(texts)
                    self.batch_supported = False            # servidor antiguo sin /api/embed
                else:
                    r.raise_for_status()
                    self.batch_supported = True
                    embs = r.json().get("embeddings") or []
                    if len(embs) == len(texts):
                        vecs = [normalize(e) for e in embs]
                        if any(v is not None for v in vecs):
                            self._ok(vecs)
                        else:
                            self._fail("Ollama devolvió vectores vacíos")
                        return vecs
                    logger.debug("respuesta de /api/embed con %d vectores para %d textos", len(embs), len(texts))
                    return [None] * len(texts)
            except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
                self._off_until = time.monotonic() + 30
                self._fail("Ollama no responde")
                logger.debug("embeddings no disponibles: %s", exc)
                return [None] * len(texts)
            except Exception as exc:                        # noqa: BLE001
                self._fail(f"{type(exc).__name__}: {str(exc)[:160]}")
                logger.debug("embed por lotes falló: %s", exc)
                return [None] * len(texts)
        out: list[array | None] = []
        for t in texts:                                      # respaldo: una llamada por texto
            out.append(await self._embed_legacy(t, kind))
        return out

    async def _embed_legacy(self, text: str, kind: str) -> array | None:
        try:
            r = await _http().post(f"{self.url}/api/embeddings",
                                   json={"model": self.model, "prompt": self._text(text, kind),
                                         "keep_alive": os.environ.get("ANDROMEDA_KEEP_ALIVE") or "30m"},
                                   timeout=15.0)
            if r.status_code == 404:
                self._off_until = time.monotonic() + 300
                return None
            r.raise_for_status()
            return normalize(r.json().get("embedding"))
        except (httpx.ConnectError, httpx.ConnectTimeout):
            self._off_until = time.monotonic() + 30
            return None
        except Exception as exc:                            # noqa: BLE001
            logger.debug("embedding falló: %s", exc)
            return None

    async def embed_one(self, text: str, kind: str = "document") -> array | None:
        r = await self.embed_batch([text], kind)
        return r[0] if r else None
