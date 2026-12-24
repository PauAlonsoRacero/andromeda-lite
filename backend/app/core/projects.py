"""Compatibilidad con app.memory.projects."""
import sys

from app.memory import projects as _implementation

sys.modules[__name__] = _implementation
