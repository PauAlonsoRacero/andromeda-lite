"""Compatibilidad con app.execution.code_mcp_project."""
import sys

from app.execution import code_mcp_project as _implementation

sys.modules[__name__] = _implementation
