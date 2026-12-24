"""Compatibilidad con app.diagnostics.selftest_memoria."""
import sys

from app.diagnostics import selftest_memoria as _implementation

sys.modules[__name__] = _implementation
