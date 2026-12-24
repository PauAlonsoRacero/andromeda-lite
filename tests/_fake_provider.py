"""Adaptador falso reutilizable de ModelProvider (AND-01). Sin red: guarda lo que «saldría» y permite guionizar fallos.

Uso: `FakeProvider(local=False, caps=Capabilities(tools=False))`; `p.calls` registra cada operación con sus argumentos;
`strict=True` hace que chat/stream fallen con UnsupportedCapability si se pide algo que `caps` declara como False."""
from __future__ import annotations

import copy

from app.providers.base import Capabilities, ChatResult, ModelProvider, ProviderError


class UnsupportedCapability(ProviderError):
    """Se pidió una capacidad (tools/vision/json) que el modelo declara no soportar."""

    def __init__(self, capability: str):
        super().__init__(f"El modelo no soporta {capability}.", 400)
        self.capability = capability


def check_capabilities(caps: Capabilities, *, tools=None, messages=None, format=None) -> None:
    """Falla explícito si lo pedido está declarado como False. None (desconocido) no bloquea: se decide al medirlo (P22)."""
    if tools and caps.tools is False:
        raise UnsupportedCapability("tools")
    if format is not None and caps.structured_output is False:
        raise UnsupportedCapability("json")
    if any(isinstance(m, dict) and m.get("images") for m in (messages or [])) and caps.vision is False:
        raise UnsupportedCapability("vision")


class FakeProvider(ModelProvider):
    kind = "fake"

    def __init__(self, id: str = "fake", *, local: bool = True, caps: Capabilities | None = None, strict: bool = True,
                 reply: str = "hola", tool_calls: list[dict] | None = None, fail: Exception | None = None):
        self.id, self.local, self.strict = id, local, strict
        self.base_url = "http://127.0.0.1:1" if local else "https://api.ejemplo.invalid"
        self.caps = caps or Capabilities(tools=True, vision=True, structured_output=True, embedding=True)
        self.reply, self.tool_calls, self.fail = reply, tool_calls or [], fail
        self.calls: list[tuple[str, dict]] = []

    def _rec(self, op, **kw):
        self.calls.append((op, copy.deepcopy(kw)))
        if self.fail is not None:
            raise self.fail
        if self.strict and op in ("chat", "stream"):
            check_capabilities(self.caps, tools=kw.get("tools"), messages=kw.get("messages"), format=kw.get("format"))

    async def chat(self, model, messages, *, tools=None, format=None, options=None, keep_alive=None, think=None) -> ChatResult:
        self._rec("chat", model=model, messages=messages, tools=tools, format=format)
        return ChatResult(content=self.reply, tool_calls=list(self.tool_calls if tools else []), prompt_tokens=7, completion_tokens=2)

    async def stream(self, model, messages, *, tools=None, format=None, options=None, keep_alive=None, think=None):
        self._rec("stream", model=model, messages=messages, tools=tools, format=format)
        for parte in (self.reply[:2], self.reply[2:]):
            yield {"message": {"content": parte}, "done": False}
        yield {"done": True}

    async def embed(self, model, texts):
        self._rec("embed", model=model, texts=list(texts))
        if self.caps.embedding is False:
            raise UnsupportedCapability("embedding")
        return [[0.1, 0.2] for _ in texts]

    async def list_models(self):
        self._rec("list_models")
        return ["fake-model"]

    async def show(self, model):
        self._rec("show", model=model)
        return self.caps

    async def health(self):
        return {"ok": True}
