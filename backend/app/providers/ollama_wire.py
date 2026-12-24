"""Intercambio HTTP de inferencia del motor Ollama."""

from collections.abc import AsyncIterator
from contextlib import aclosing, asynccontextmanager

from app.providers.turn import StreamIncomplete


async def post(base: str, payload: dict, timeout, *, client=None):
    from app.providers import ollama_http, single_model
    if client is not None:
        return await client.post(f"{base.rstrip('/')}/api/chat", json=payload, timeout=timeout)
    async with single_model.generation_slot(base, payload.get("model")), ollama_http.session() as client:
        return await post(base, payload, timeout, client=client)


@asynccontextmanager
async def stream(base: str, payload: dict, timeout, *, client=None):
    """Mantiene reservado el modelo hasta que se consume o cierra la respuesta."""
    from app.providers import ollama_http, single_model

    if client is None:
        async with ollama_http.session() as session:
            async with stream(base, payload, timeout, client=session) as response:
                yield response
        return
    async with single_model.generation_slot(base, payload.get("model")):
        async with client.stream("POST", f"{base.rstrip('/')}/api/chat", json=payload, timeout=timeout) as response:
            yield response


async def frames(response, *, strict: bool = False) -> AsyncIterator[dict]:
    """Entrega marcos NDJSON validados hasta el terminal; EOF anterior es un corte."""
    from app.providers import ollama_http

    stats = ollama_http.NDJSONStats(max_invalid=0) if strict else None
    async with aclosing(ollama_http.ndjson(response, stats)) as chunks:
        async for frame in chunks:
            if strict and frame.get("error"):
                raise ollama_http.OllamaStreamError("Ollama informó de un error en el stream")
            yield frame
            if frame.get("done"):
                return
    raise StreamIncomplete()
