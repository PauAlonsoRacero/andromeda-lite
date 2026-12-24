"""Compatibilidad con app.memory.project_rag."""
import sys

from app.memory import project_rag as _implementation

sys.modules[__name__] = _implementation
