"""Compatibilidad con app.harness.instruction_audit."""
import sys

from app.harness import instruction_audit as _implementation

sys.modules[__name__] = _implementation
