"""Compatibilidad con app.harness.subagents."""
import sys

from app.harness import subagents as _implementation

sys.modules[__name__] = _implementation
