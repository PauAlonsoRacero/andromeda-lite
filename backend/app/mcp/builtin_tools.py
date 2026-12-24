"""Compatibilidad con app.execution.mcp_builtins."""
import sys

from app.execution import mcp_builtins as _implementation

sys.modules[__name__] = _implementation
