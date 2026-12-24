"""Compatibilidad con app.harness.prompts."""
import sys

from app.observability import prompt_versions as _implementation

sys.modules[__name__] = _implementation
