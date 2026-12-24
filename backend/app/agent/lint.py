"""Compatibilidad con app.execution.lint."""
import sys

from app.execution import lint as _implementation

sys.modules[__name__] = _implementation
