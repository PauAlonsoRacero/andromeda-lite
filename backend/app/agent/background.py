"""Compatibilidad con app.execution.background."""
import sys

from app.execution import background as _implementation

sys.modules[__name__] = _implementation
