"""Compatibilidad con app.execution.code_pty."""
import sys

from app.execution import code_pty as _implementation

sys.modules[__name__] = _implementation
