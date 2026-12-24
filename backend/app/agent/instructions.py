"""Compatibilidad con app.workspace.instructions."""
import sys

from app.workspace import instructions as _implementation

sys.modules[__name__] = _implementation
