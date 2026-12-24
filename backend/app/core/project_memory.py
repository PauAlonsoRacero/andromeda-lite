"""Compatibilidad con app.memory.project_memory."""
import sys

from app.memory import project_memory as _implementation

sys.modules[__name__] = _implementation
