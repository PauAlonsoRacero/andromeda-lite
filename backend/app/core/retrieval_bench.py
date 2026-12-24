"""Compatibilidad con app.memory.retrieval_bench."""
import sys

from app.memory import retrieval_bench as _implementation

sys.modules[__name__] = _implementation
