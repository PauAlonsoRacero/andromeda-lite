"""Compatibilidad con app.harness.prompt_builder."""
import sys

from app.harness import prompt_builder as _implementation

sys.modules[__name__] = _implementation
