"""Compatibilidad con app.providers.ollama_http."""
import sys

from app.providers import ollama_http as _implementation

sys.modules[__name__] = _implementation
