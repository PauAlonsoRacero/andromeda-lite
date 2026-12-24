"""Compatibilidad con app.execution.mcp_manager."""
import sys

from app.execution import mcp_manager as _implementation

sys.modules[__name__] = _implementation
