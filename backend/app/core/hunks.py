"""Compatibilidad con app.workspace.hunks."""
import sys

from app.workspace import hunks as _implementation

sys.modules[__name__] = _implementation
