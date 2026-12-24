"""Compatibilidad con app.execution.file_actions."""
import sys

from app.execution import file_actions as _implementation

sys.modules[__name__] = _implementation
