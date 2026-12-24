"""Compatibilidad con app.harness.instruction_context."""
import sys

from app.harness import instruction_context as _implementation

sys.modules[__name__] = _implementation
