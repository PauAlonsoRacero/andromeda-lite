"""Compatibilidad con app.diagnostics.selftest."""
import sys

from app.diagnostics import selftest as _implementation

sys.modules[__name__] = _implementation
