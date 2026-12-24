"""Compatibilidad con app.diagnostics.selftest_escala."""
import sys

from app.diagnostics import selftest_escala as _implementation

sys.modules[__name__] = _implementation
