"""Compatibilidad con app.execution.sandbox."""
import sys

from app.execution import sandbox as _implementation

sys.modules[__name__] = _implementation
