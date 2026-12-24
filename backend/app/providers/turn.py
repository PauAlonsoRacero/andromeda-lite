"""Contrato de respuesta entre el proveedor y el bucle del agente."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field


@dataclass
class ModelReply:
    content: str = ""
    tool_calls: list[dict] = field(default_factory=list)      # [{"name": str, "arguments": dict}]
    usage: dict = field(default_factory=dict)                 # métricas de Ollama (prompt_eval_count, …)


ChatFn = Callable[[list[dict], dict], Awaitable[ModelReply]]


class StreamIncomplete(Exception):
    """V2-HAR-02: el stream terminó (EOF/corte) SIN el terminal `done` del proveedor. La respuesta es incompleta: no se
    ejecutan `tool_calls` parciales ni se reintenta a ciegas (un efecto ambiguo no se repite). `partial` = texto recibido."""

    def __init__(self, msg: str = "la respuesta del modelo se cortó antes de terminar", partial: str = ""):
        super().__init__(msg)
        self.partial = partial
