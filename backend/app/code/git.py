"""Compatibilidad con app.workspace.git."""
import sys

from app.workspace import git as _implementation

sys.modules[__name__] = _implementation
