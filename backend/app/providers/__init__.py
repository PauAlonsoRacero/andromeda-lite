"""Capa de proveedores de modelos (P21). Ver docs/providers.md."""
from .base import Capabilities, ChatResult, ModelProvider, ProviderError  # noqa: F401
from .registry import get_provider, registry  # noqa: F401
