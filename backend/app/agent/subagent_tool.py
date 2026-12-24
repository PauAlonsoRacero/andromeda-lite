"""Compatibilidad con app.harness.subagent_tool."""
import sys

from app.harness import subagent_tool as _implementation

sys.modules[__name__] = _implementation
