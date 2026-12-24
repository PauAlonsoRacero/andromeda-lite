"""Compatibilidad con app.execution.winsandbox."""
import sys

from app.execution import winsandbox as _implementation

sys.modules[__name__] = _implementation
