"""Compatibilidad con app.execution.mcp_executor."""
import sys

from app.execution import mcp_executor as _implementation

sys.modules[__name__] = _implementation
