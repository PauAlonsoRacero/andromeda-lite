"""Compatibilidad con app.memory.project_store."""
import sys

from app.memory import project_store as _implementation

sys.modules[__name__] = _implementation
