"""Compatibilidad con app.memory.rerank."""
import sys

from app.memory import rerank as _implementation

sys.modules[__name__] = _implementation
