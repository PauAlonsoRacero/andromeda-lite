"""Compatibilidad con app.execution.isolation."""
import sys

from app.execution import isolation as _implementation

sys.modules[__name__] = _implementation
