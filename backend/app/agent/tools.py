"""Compatibilidad con app.execution.tools."""
import sys

from app.execution import tools as _implementation

sys.modules[__name__] = _implementation
