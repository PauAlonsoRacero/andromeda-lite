"""Compatibilidad con app.memory.rag_retrieval."""
import sys

from app.memory import rag_retrieval as _implementation

sys.modules[__name__] = _implementation
