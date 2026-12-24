"""Compatibilidad con app.diagnostics.selftest_interfaz."""
import sys

from app.diagnostics import selftest_interfaz as _implementation

sys.modules[__name__] = _implementation
