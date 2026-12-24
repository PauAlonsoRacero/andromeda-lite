"""ollama_http.py — un único cliente httpx para Ollama (maestro 1.2 §9.8.1).

Qué resuelve:
  · Un solo `httpx.AsyncClient` en el `lifespan` (conexiones reutilizadas) en vez de uno por petición (había ~60 sitios).
  · Timeouts SEPARADOS: conexión corta (Ollama local responde al instante o no está), escritura, cola del pool y lectura larga
    (la primera lectura incluye la carga del modelo, que en discos lentos tarda minutos).
  · `trust_env=False`: el tráfico a Ollama es a localhost y nunca debe ir por un proxy del entorno (HTTPS_PROXY).
  · Lectura NDJSON que NO descarta líneas inválidas en silencio: las cuenta, avisa (sin volcar contenido) y, pasado un límite,
    falla. Una línea `{"error": ...}` a mitad de stream es un error real (antes terminaba como respuesta vacía).

Sin cliente instalado (tests, CLI) `session()` abre uno efímero con la misma configuración.
NO VERIFICADO contra un Ollama real: el formato exacto de los errores a mitad de stream.
"""
from __future__ import annotations

import asyncio
import json
import logging
import threading
from collections.abc import AsyncIterator
from contextlib import aclosing, asynccontextmanager
from dataclasses import dataclass, field

import httpx

log = logging.getLogger("andromeda.ollama_http")

from app.platform_support import timeouts as _to  # noqa: E402
# CORE-08: conexión (arranque) y lectura entre fragmentos (incluye cargar el modelo) salen del mapa único
CONNECT_S, WRITE_S, POOL_S, READ_S = _to.get("OLLAMA_CONNECT_S"), 30.0, 10.0, _to.get("OLLAMA_READ_S")
MAX_INVALID_LINES = 3
MAX_LINE_CHARS = 8 * 1024 * 1024          # V2-HAR-02: una línea NDJSON mayor se trata como stream roto (no crece sin tope)

_clients: dict[asyncio.AbstractEventLoop, httpx.AsyncClient] = {}
_clients_lock = threading.Lock()


class NDJSONError(Exception):
    """Demasiadas líneas del stream no eran JSON válido."""


class OllamaStreamError(Exception):
    """Ollama avisó de un error dentro del propio stream (`{"error": "..."}`)."""


def timeouts(read: float | None = None) -> httpx.Timeout:
    return httpx.Timeout(connect=CONNECT_S, read=READ_S if read is None else read, write=WRITE_S, pool=POOL_S)


def _new() -> httpx.AsyncClient:
    return httpx.AsyncClient(trust_env=False, timeout=timeouts(),
                             limits=httpx.Limits(max_connections=20, max_keepalive_connections=10, keepalive_expiry=60.0))


def install() -> httpx.AsyncClient:
    """Crea el cliente compartido (lifespan). Idempotente."""
    loop = asyncio.get_running_loop()
    with _clients_lock:
        client = _clients.get(loop)
        if client is None or client.is_closed:
            client = _clients[loop] = _new()
    return client


async def close() -> None:
    loop = asyncio.get_running_loop()
    with _clients_lock:
        client = _clients.pop(loop, None)
    if client is not None and not client.is_closed:
        await client.aclose()


def shared() -> httpx.AsyncClient | None:
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return None
    with _clients_lock:
        client = _clients.get(loop)
    return client if client is not None and not client.is_closed else None


@asynccontextmanager
async def session() -> AsyncIterator[httpx.AsyncClient]:
    """El cliente compartido (que NO se cierra al salir) o uno efímero (que sí)."""
    c = shared()
    if c is not None:
        yield c
        return
    async with _new() as tmp:
        yield tmp


@dataclass
class NDJSONStats:
    lines: int = 0
    invalid: int = 0
    max_invalid: int = MAX_INVALID_LINES
    samples: list[int] = field(default_factory=list)       # solo longitudes: el contenido puede ser del usuario

    def bad(self, raw: str) -> None:
        self.invalid += 1
        if len(self.samples) < 5:
            self.samples.append(len(raw))
        log.warning("línea NDJSON no válida de Ollama (%d caracteres, %d en este stream)", len(raw), self.invalid)
        if self.invalid > self.max_invalid:
            raise NDJSONError(f"{self.invalid} líneas no válidas en el stream de Ollama")


def parse_line(raw: str, stats: NDJSONStats) -> dict | None:
    """Una línea → dict, o None si era vacía/inválida (contada). Un `{"error"}` sin `message` levanta OllamaStreamError."""
    if not raw or not raw.strip():
        return None
    stats.lines += 1
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        stats.bad(raw)
        return None
    if not isinstance(data, dict):
        stats.bad(raw)
        return None
    if data.get("error") and not data.get("message"):
        raise OllamaStreamError(str(data["error"])[:300])
    return data


async def _bounded_lines(response: httpx.Response) -> AsyncIterator[str]:
    """Acota los bytes pendientes antes de intentar decodificar una línea."""
    if not hasattr(response, "aiter_bytes"):
        async with aclosing(response.aiter_lines()) as lines:
            async for line in lines:
                if len(line) > MAX_LINE_CHARS:
                    raise NDJSONError("línea NDJSON demasiado grande")
                yield line
        return

    pending = bytearray()
    async with aclosing(response.aiter_bytes()) as chunks:
        async for chunk in chunks:
            parts = chunk.split(b"\n")
            for part in parts[:-1]:
                if len(pending) + len(part) > MAX_LINE_CHARS:
                    raise NDJSONError("línea NDJSON demasiado grande")
                pending.extend(part)
                yield pending.decode("utf-8", errors="replace")
                pending.clear()
            if len(pending) + len(parts[-1]) > MAX_LINE_CHARS:
                raise NDJSONError("línea NDJSON demasiado grande")
            pending.extend(parts[-1])
    if pending:
        yield pending.decode("utf-8", errors="replace")


async def ndjson(response: httpx.Response, stats: NDJSONStats | None = None) -> AsyncIterator[dict]:
    stats = stats if stats is not None else NDJSONStats()
    from app.observability import activity
    activity.begin()
    try:
        async with aclosing(_bounded_lines(response)) as lines:
            async for line in lines:
                activity.touch()
                parsed = parse_line(line, stats)
                if parsed is not None:
                    yield parsed
    finally:
        activity.end()
