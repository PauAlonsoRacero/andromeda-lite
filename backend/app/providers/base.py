"""providers/base.py — contrato común de un proveedor de modelos (P21)."""
from __future__ import annotations

import abc
from dataclasses import dataclass, field
from typing import AsyncIterator


class ProviderError(Exception):
    """Fallo del proveedor con un mensaje que se puede enseñar al usuario."""

    def __init__(self, msg: str, status: int | None = None):
        super().__init__(msg)
        self.status = status


@dataclass
class Capabilities:
    """Lo que el modelo DECLARA (o se mide). `None` = desconocido: nunca se da por bueno."""
    tools: bool | None = None
    vision: bool | None = None
    thinking: bool | None = None
    structured_output: bool | None = None
    embedding: bool | None = None
    ctx_max: int | None = None
    quant: str | None = None
    params_b: float | None = None
    tools_verified: bool = False             # P22: solo True si pasó la sonda
    source: str = "declarado"                # declarado | medido | heuristica

    def as_dict(self) -> dict:
        return {k: getattr(self, k) for k in self.__dataclass_fields__}


@dataclass
class ChatResult:
    content: str = ""
    tool_calls: list[dict] = field(default_factory=list)
    thinking: str = ""
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    prompt_ms: float | None = None
    load_ms: float | None = None
    raw: dict = field(default_factory=dict)


class ModelProvider(abc.ABC):
    id: str = ""
    kind: str = ""
    local: bool = True                       # ¿los prompts se quedan en esta máquina?

    @abc.abstractmethod
    async def chat(self, model: str, messages: list[dict], *, tools: list[dict] | None = None, format=None,
                   options: dict | None = None, keep_alive: str | None = None, think=None) -> ChatResult: ...

    @abc.abstractmethod
    def stream(self, model: str, messages: list[dict], *, tools: list[dict] | None = None, format=None,
               options: dict | None = None, keep_alive: str | None = None, think=None) -> AsyncIterator[dict]: ...

    @abc.abstractmethod
    async def embed(self, model: str, texts: list[str]) -> list[list[float]]: ...

    @abc.abstractmethod
    async def list_models(self) -> list[str]: ...

    @abc.abstractmethod
    async def show(self, model: str) -> Capabilities: ...

    @abc.abstractmethod
    async def health(self) -> dict: ...

    async def unload(self, model: str) -> bool:      # opcional
        return False

    async def loaded(self) -> list[dict]:            # opcional (/api/ps): para la penalización por cambio de modelo
        return []
