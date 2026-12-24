"""Compatibilidad con app.execution.command_classifier."""
import sys

from app.execution import command_classifier as _implementation

sys.modules[__name__] = _implementation
