"""providers/ollama.py — API nativa de Ollama con el cliente HTTP compartido (P21)."""
from __future__ import annotations

import asyncio
from contextlib import aclosing
import json
import os
from typing import AsyncIterator

import httpx

from . import ollama_wire
from .base import Capabilities, ChatResult, ModelProvider, ProviderError

RETRIES = 3


def _num_ctx(model: str, options: dict | None) -> dict:
    """SIEMPRE con num_ctx: hardware + perfil de carga fijo del modelo (sin recargas por opciones distintas)."""
    from app.providers.inference_tuning import current_hardware, options_from_hardware
    from app.providers.load_profile import PROFILES
    opciones, _ = PROFILES.apply(model, options_from_hardware(dict(options or {}), current_hardware()))
    return opciones


class OllamaProvider(ModelProvider):
    kind = "ollama"
    local = True

    def __init__(self, base_url: str, id: str = "ollama", transport: httpx.AsyncBaseTransport | None = None):
        self.base_url, self.id = base_url.rstrip("/"), id
        self._transport = transport          # solo pruebas

    def _client(self):
        if self._transport is not None:
            return httpx.AsyncClient(transport=self._transport, base_url=self.base_url, trust_env=False)
        from app.providers.ollama_http import session
        return session()

    async def _post(self, path: str, body: dict, timeout: float = 300.0) -> dict:
        last = None
        for intento in range(RETRIES):
            try:
                async with self._client() as c:
                    if path == "/api/chat":
                        r = await ollama_wire.post(self.base_url, body, timeout, client=c)
                    else:
                        r = await c.post(self.base_url + path if self._transport is None else path, json=body, timeout=timeout)
                if r.status_code >= 400:
                    from app.providers.inference_backend import explain_error
                    raise ProviderError(explain_error(r.status_code, r.text, body.get("model", "")), r.status_code)
                return r.json()
            except httpx.ConnectError as exc:     # solo errores de conexión se reintentan (Ollama arrancando)
                last = exc
                if intento < RETRIES - 1:
                    await asyncio.sleep(0.5 * (2 ** intento))
            except httpx.TimeoutException as exc:
                raise ProviderError(f"El modelo tardó demasiado ({type(exc).__name__}).") from exc
        raise ProviderError(f"Ollama no responde en {self.base_url}: {last}")

    async def _get(self, path: str, timeout: float = 10.0) -> dict:
        try:
            async with self._client() as c:
                r = await c.get(self.base_url + path if self._transport is None else path, timeout=timeout)
            r.raise_for_status()
            return r.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise ProviderError(f"Ollama: {exc}") from exc

    def _body(self, model, messages, tools, format, options, keep_alive, think, stream: bool) -> dict:
        body = {"model": model, "messages": messages, "stream": stream, "options": _num_ctx(model, options),
                "keep_alive": keep_alive or os.environ.get("ANDROMEDA_KEEP_ALIVE") or "30m"}
        if tools:
            body["tools"] = tools
        if format is not None:
            body["format"] = format
        if think is not None and format is None:     # HN4: nunca `think` y `format` juntos
            body["think"] = think
        return body

    def _slot(self, model):
        """Lite (lote HARNESS-RONDA2): toda generación por el proveedor (revisión periódica de memoria, compactación…) pasa por el
        mismo cerrojo de un solo LLM que el chat y el agente. Con transporte de pruebas no hay Ollama al que preguntar /api/ps."""
        import contextlib
        from app.providers import single_model
        if self._transport is not None or single_model.is_embedding(model):
            return contextlib.nullcontext()
        return single_model.generation_slot(self.base_url, model)

    async def chat(self, model, messages, *, tools=None, format=None, options=None, keep_alive=None, think=None) -> ChatResult:
        async with self._slot(model):
            d = await self._post("/api/chat", self._body(model, messages, tools, format, options, keep_alive, think, False))
        m = d.get("message") or {}
        return ChatResult(content=m.get("content", "") or d.get("response", ""), tool_calls=m.get("tool_calls") or [],
                          thinking=m.get("thinking", "") or "", prompt_tokens=d.get("prompt_eval_count"),
                          completion_tokens=d.get("eval_count"),
                          prompt_ms=(d.get("prompt_eval_duration") or 0) / 1e6 or None,
                          load_ms=(d.get("load_duration") or 0) / 1e6 or None, raw=d)

    async def stream(self, model, messages, *, tools=None, format=None, options=None, keep_alive=None, think=None) -> AsyncIterator[dict]:
        try:
            async with aclosing(self._stream(model, messages, tools, format, options, keep_alive, think)) as frames:
                async for frame in frames:
                    yield frame
        except httpx.TimeoutException as exc:                 # AND-01: mismo contrato de errores que chat()
            raise ProviderError(f"El modelo tardó demasiado ({type(exc).__name__}).") from exc
        except httpx.HTTPError as exc:
            raise ProviderError(f"Ollama no responde en {self.base_url}: {type(exc).__name__}") from exc

    async def _stream(self, model, messages, tools, format, options, keep_alive, think) -> AsyncIterator[dict]:
        body = self._body(model, messages, tools, format, options, keep_alive, think, True)
        async with self._slot(model), self._client() as c:
            async with ollama_wire.stream(self.base_url, body, 300.0, client=c) as response:
                if response.status_code >= 400:
                    from app.providers.inference_backend import explain_error
                    error = (await response.aread()).decode("utf-8", "replace")
                    raise ProviderError(explain_error(response.status_code, error, model), response.status_code)
                from app.providers import ollama_http
                from app.providers.turn import StreamIncomplete
                try:
                    async with aclosing(ollama_wire.frames(response)) as frames:
                        async for frame in frames:
                            yield frame
                except (ollama_http.NDJSONError, ollama_http.OllamaStreamError) as exc:
                    raise ProviderError(f"Respuesta de Ollama interrumpida: {exc}") from exc
                except StreamIncomplete as exc:
                    raise ProviderError("La respuesta del modelo se cortó antes de terminar (stream incompleto).") from exc

    async def embed(self, model, texts) -> list[list[float]]:
        d = await self._post("/api/embed", {"model": model, "input": list(texts), "keep_alive": "30m"}, timeout=120.0)
        return d.get("embeddings") or []

    async def list_models(self) -> list[str]:
        return [m.get("name", "") for m in (await self._get("/api/tags")).get("models", [])]

    async def show(self, model) -> Capabilities:
        d = await self._post("/api/show", {"model": model}, timeout=15.0)
        caps = set(d.get("capabilities") or [])
        info = d.get("model_info") or {}
        ctx = next((int(v) for k, v in info.items() if k.endswith(".context_length") and isinstance(v, (int, float))), None)
        det = d.get("details") or {}
        size = str(det.get("parameter_size") or "").upper().rstrip("B")
        try:
            params = float(size) if size else None
        except ValueError:
            params = None
        declarado = bool(caps)
        return Capabilities(tools=("tools" in caps) if declarado else None, vision=("vision" in caps) if declarado else None,
                            thinking=("thinking" in caps) if declarado else None,
                            structured_output=None, embedding=("embedding" in caps) if declarado else None,
                            ctx_max=ctx, quant=det.get("quantization_level"), params_b=params)

    async def health(self) -> dict:
        try:
            v = await self._get("/api/version", timeout=3.0)
            return {"ok": True, "version": v.get("version")}
        except ProviderError as exc:
            return {"ok": False, "error": str(exc)}

    async def loaded(self) -> list[dict]:
        try:
            return (await self._get("/api/ps", timeout=3.0)).get("models", [])
        except ProviderError:
            return []

    async def unload(self, model: str) -> bool:
        try:
            await self._post("/api/generate", {"model": model, "keep_alive": 0}, timeout=15.0)
            return True
        except ProviderError:
            return False
