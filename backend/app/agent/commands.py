"""Compatibilidad con app.execution.commands."""
import sys

from app.execution import commands as _implementation

sys.modules[__name__] = _implementation
