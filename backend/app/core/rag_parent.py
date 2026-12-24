"""Compatibilidad con app.memory.rag_parent."""
import sys

from app.memory import rag_parent as _implementation

sys.modules[__name__] = _implementation
