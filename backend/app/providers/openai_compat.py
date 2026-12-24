"""providers/openai_compat.py — servidores con API compatible con OpenAI (LM Studio, llama.cpp server, vLLM, llama-swap,
LiteLLM). Clave opcional desde el almacén de secretos; nunca se registra."""
from __future__ import annotations

import json
from typing import AsyncIterator

import httpx

from .base import Capabilities, ChatResult, ModelProvider, ProviderError


def _es_local(url: str) -> bool:
    from urllib.parse import urlparse
    h = (urlparse(url).hostname or "").lower()
    return h in ("localhost", "127.0.0.1", "::1") or h.endswith(".local")


class OpenAICompatProvider(ModelProvider):
    kind = "openai_compat"

    def __init__(self, base_url: str, id: str = "openai", api_key_name: str | None = None,
                 transport: httpx.AsyncBaseTransport | None = None):
        self.base_url, self.id, self.api_key_name = base_url.rstrip("/"), id, api_key_name
        self.local = _es_local(base_url)
        self._transport = transport

    def _headers(self) -> dict:
        if not self.api_key_name:
            return {}
        from app.security import secrets_store
        k = secrets_store.get(self.api_key_name)
        if k:
            from app.security.credentials import remember_live      # AND-06: así scrub()/redact() ocultan el valor exacto en errores y trazas
            remember_live(k)
        return {"Authorization": f"Bearer {k}"} if k else {}

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(base_url=self.base_url, transport=self._transport, trust_env=False,
                                 headers=self._headers(), timeout=httpx.Timeout(300.0, connect=5.0))

    @staticmethod
    def _json(r) -> dict:
        try:
            d = r.json()
        except ValueError as exc:
            raise ProviderError("El servidor devolvió una respuesta que no es JSON.", r.status_code) from exc
        return d if isinstance(d, dict) else {}

    @staticmethod
    def _body(model, messages, tools, format, options, stream) -> dict:
        o = options or {}
        body = {"model": model, "messages": messages, "stream": stream}
        for a, b in (("temperature", "temperature"), ("num_predict", "max_tokens"), ("top_p", "top_p"), ("seed", "seed")):
            if a in o:
                body[b] = o[a]
        if tools:
            body["tools"] = tools
        if isinstance(format, dict):
            body["response_format"] = {"type": "json_schema", "json_schema": {"name": "salida", "schema": format}}
        elif format == "json":
            body["response_format"] = {"type": "json_object"}
        return body

    async def chat(self, model, messages, *, tools=None, format=None, options=None, keep_alive=None, think=None) -> ChatResult:
        try:
            async with self._client() as c:
                r = await c.post("/v1/chat/completions", json=self._body(model, messages, tools, format, options, False))
        except httpx.TimeoutException as exc:
            raise ProviderError("El servidor tardó demasiado.") from exc
        except httpx.HTTPError as exc:
            raise ProviderError(f"No se pudo conectar con {self.base_url}: {type(exc).__name__}") from exc
        if r.status_code >= 300:                      # AND-06: 3xx no se sigue (la clave no viaja a otro host) y es error, no JSON vacío
            raise ProviderError(f"El servidor respondió {r.status_code}: {r.text[:200]}", r.status_code)
        d = self._json(r)
        msg = ((d.get("choices") or [{}])[0].get("message") or {})
        calls = []
        for tc in msg.get("tool_calls") or []:
            f = tc.get("function") or {}
            args = f.get("arguments")
            try:
                args = json.loads(args) if isinstance(args, str) else (args or {})
            except ValueError:
                args = {"_raw": args}
            calls.append({"function": {"name": f.get("name", ""), "arguments": args}})
        u = d.get("usage") or {}
        return ChatResult(content=msg.get("content") or "", tool_calls=calls, prompt_tokens=u.get("prompt_tokens"),
                          completion_tokens=u.get("completion_tokens"), raw=d)

    async def stream(self, model, messages, *, tools=None, format=None, options=None, keep_alive=None, think=None) -> AsyncIterator[dict]:
        try:
            async for x in self._stream(model, messages, tools, format, options):
                yield x
        except httpx.TimeoutException as exc:
            raise ProviderError("El servidor tardó demasiado.") from exc
        except httpx.HTTPError as exc:
            raise ProviderError(f"No se pudo conectar con {self.base_url}: {type(exc).__name__}") from exc

    async def _stream(self, model, messages, tools, format, options) -> AsyncIterator[dict]:
        async with self._client() as c:
            async with c.stream("POST", "/v1/chat/completions", json=self._body(model, messages, tools, format, options, True)) as r:
                if r.status_code >= 300:
                    raise ProviderError(f"El servidor respondió {r.status_code}", r.status_code)
                rotas, finish = 0, False
                async for linea in r.aiter_lines():
                    if not linea.startswith("data:"):
                        continue
                    dato = linea[5:].strip()
                    if dato == "[DONE]":
                        yield {"done": True}
                        return
                    try:
                        ch = (json.loads(dato).get("choices") or [{}])[0]
                        delta = ch.get("delta") or {}
                    except (ValueError, AttributeError):
                        rotas += 1                                   # no se descarta en silencio: pasado un límite, falla
                        if rotas > 3:
                            raise ProviderError("Demasiados eventos no válidos en el stream del servidor.")
                        continue
                    finish = finish or bool(ch.get("finish_reason"))
                    yield {"message": {"content": delta.get("content") or ""}, "done": False}   # forma de Ollama
                if finish:                                           # terminó con finish_reason aunque no mandara [DONE]
                    yield {"done": True}
                    return
                raise ProviderError("El servidor cortó la respuesta antes de terminar (sin [DONE] ni finish_reason).")

    async def embed(self, model, texts) -> list[list[float]]:
        async with self._client() as c:
            r = await c.post("/v1/embeddings", json={"model": model, "input": list(texts)})
        if r.status_code >= 300:
            raise ProviderError(f"El servidor respondió {r.status_code}", r.status_code)
        return [x.get("embedding") for x in self._json(r).get("data", [])]

    async def list_models(self) -> list[str]:
        async with self._client() as c:
            r = await c.get("/v1/models")
        if r.status_code >= 300:
            raise ProviderError(f"El servidor respondió {r.status_code}", r.status_code)
        return [m.get("id", "") for m in self._json(r).get("data", [])]

    async def show(self, model) -> Capabilities:
        return Capabilities(source="desconocido")      # la API no informa: todo desconocido hasta medirlo (P22)

    async def health(self) -> dict:
        try:
            return {"ok": bool(await self.list_models())}
        except (ProviderError, httpx.HTTPError) as exc:
            return {"ok": False, "error": str(exc)}
