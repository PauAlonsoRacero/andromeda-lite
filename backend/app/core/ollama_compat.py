"""Compatibilidad con app.providers.ollama_compat."""
import sys

from app.providers import ollama_compat as _implementation

sys.modules[__name__] = _implementation
