"""Entrada de inferencia del harness y selección de proveedores registrados."""
from __future__ import annotations

from app.providers.registry import provider_for as provider_for
from app.providers.turn import ChatFn
from app.providers.inference_backend import OllamaBackend


def local_chat(base_url: str, model: str, *, options: dict | None = None) -> ChatFn:
    """Inferencia directa del motor local para perfiles sin herramientas ni salida a red."""
    return OllamaBackend(base_url, model, options=options).chat


def make_chat(base_url: str, model: str, *, timeout: float = 300.0, options: dict | None = None,
              keep_alive: str | int = "30m", think_level: str | None = None) -> ChatFn:
    from app.providers.compat_chat import local_compat_chat   # 1.2: llama.cpp, MLX, LM Studio… en esta máquina
    compat = local_compat_chat(model, options)
    if compat is not None:
        return compat
    chat = OllamaBackend(base_url, model, timeout=timeout, options=options, keep_alive=keep_alive, think_level=think_level).chat
    from app.providers.backend_chain import maybe_wrap      # AD4 BE-01: cadena de respaldo, experimental (ANDROMEDA_BACKEND_CHAIN=1); apagada = `chat` intacto
    chat = maybe_wrap(chat, model)
    from app.providers import prefix_telemetry as _pt       # AD4 BE-04: prefijo estable (orden canónico); apagado por defecto
    if not _pt.normalize_enabled():
        return chat
    inner = chat

    async def normalized(messages, opts):
        m, o = _pt.normalize_request(messages, opts)
        return await inner(m, o)
    return normalized


async def list_local_models(base_url: str) -> list[str]:
    return await OllamaBackend(base_url).list_models()
