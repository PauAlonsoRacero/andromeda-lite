"""Compatibilidad con app.memory.rag_tool."""
import sys

from app.memory import rag_tool as _implementation

sys.modules[__name__] = _implementation
