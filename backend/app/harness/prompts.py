"""Compatibilidad con app.observability.prompt_versions."""
import sys

from app.observability import prompt_versions as _implementation

sys.modules[__name__] = _implementation
