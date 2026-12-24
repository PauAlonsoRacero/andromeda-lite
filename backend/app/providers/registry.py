"""providers/registry.py — proveedores configurados (config/providers.yaml + ajustes del usuario).

Por defecto, un único proveedor Ollama en la URL resuelta (comportamiento de siempre). Un proveedor NO local solo se activa
si el usuario lo añade y confirma explícitamente (`confirmed_remote: true`) que sus prompts saldrán de su máquina.
NEW-29: además, un proveedor remoto se envuelve en `gate.GatedProvider` (clasificador S1/S2/S3 antes de enviar nada).
"""
from __future__ import annotations

import os
from pathlib import Path

from app.platform_support.fastyaml import safe_load


from .base import ModelProvider, ProviderError
from .ollama import OllamaProvider
from .gate import GatedProvider
from .openai_compat import OpenAICompatProvider, _es_local


class ProviderRegistry:
    def __init__(self, entries: list[dict] | None = None, default_url: str | None = None):
        self._p: dict[str, ModelProvider] = {}
        self._allowed: dict[str, list[str]] = {}
        self.rejected: list[str] = []
        url = default_url or self._ollama_url()
        self._p["ollama"] = OllamaProvider(url, "ollama")
        for e in entries or []:
            self.add(e)

    @staticmethod
    def _ollama_url() -> str:
        try:
            from app.config import settings
            from app.ollama_resolver import ollama_url
            return ollama_url(settings)
        except Exception:                               # noqa: BLE001
            from app.ollama_resolver import OLLAMA_PORT
            return f"http://127.0.0.1:{OLLAMA_PORT}"

    def add(self, e: dict) -> ModelProvider | None:
        pid, kind, url = str(e.get("id") or ""), e.get("type") or e.get("kind"), str(e.get("base_url") or "")
        if not pid or not url or kind not in ("ollama", "openai_compat"):
            self.rejected.append(f"{pid or '?'}: configuración incompleta")
            return None
        p = OllamaProvider(url, pid) if kind == "ollama" else OpenAICompatProvider(url, pid, e.get("api_key_name"))
        if kind == "ollama":
            p.local = _es_local(url)                     # NEW-29: un Ollama declarado en otra máquina también es remoto
        if not p.local and not e.get("confirmed_remote"):
            self.rejected.append(f"{pid}: es remoto y no se confirmó que los prompts salgan de tu máquina")
            return None
        if not p.local:
            p = GatedProvider(p)                         # NEW-29: todo lo que sale a un remoto pasa por la frontera S1/S2/S3
        self._p[pid] = p
        self._allowed[pid] = list(e.get("models") or [])
        return p

    def get(self, pid: str = "ollama") -> ModelProvider:
        if pid not in self._p:
            raise ProviderError(f"No hay ningún proveedor «{pid}» configurado.")
        return self._p[pid]

    def for_model(self, model: str) -> tuple[ModelProvider, str]:
        """«proveedor/modelo» explícito o, si un proveedor lo lista en `models`, ese; si no, Ollama."""
        if "/" in model and model.split("/", 1)[0] in self._p:
            pid, name = model.split("/", 1)
            return self._p[pid], name
        for pid, modelos in self._allowed.items():
            if model in modelos:
                return self._p[pid], model
        return self._p["ollama"], model

    def ids(self) -> list[str]:
        return list(self._p)


_REG: ProviderRegistry | None = None


def _config_path() -> Path:
    return Path(os.environ.get("ANDROMEDA_PROVIDERS_CONFIG") or "config/providers.yaml")


def registry(reload: bool = False) -> ProviderRegistry:
    global _REG
    if _REG is None or reload:
        entries = []
        try:
            entries = (safe_load(_config_path().read_text(encoding="utf-8")) or {}).get("providers") or []
        except (OSError, ValueError):
            pass
        _REG = ProviderRegistry(entries)
    return _REG


def get_provider(model: str) -> tuple[ModelProvider, str]:
    return registry().for_model(model)


def provider_for(model: str, ollama_url: str | None = None) -> tuple[ModelProvider, str]:
    """Como get_provider, pero si es Ollama respeta la URL que ya traía el llamador (un solo origen: ollama_resolver)."""
    p, name = get_provider(model)
    if p.kind == "ollama" and p.local and ollama_url and ollama_url.rstrip("/") != getattr(p, "base_url", ""):
        p = OllamaProvider(ollama_url, p.id)
    return p, name
