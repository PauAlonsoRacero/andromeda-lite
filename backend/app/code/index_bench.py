"""Compatibilidad con app.execution.code_index_bench."""
import sys

from app.execution import code_index_bench as _implementation

sys.modules[__name__] = _implementation
