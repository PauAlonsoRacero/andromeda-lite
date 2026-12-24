"""Compatibilidad con app.execution.code_tools."""
import sys

from app.execution import code_tools as _implementation

sys.modules[__name__] = _implementation
