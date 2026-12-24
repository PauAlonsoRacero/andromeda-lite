"""Compatibilidad con app.diagnostics.selftest_flow."""
import sys

from app.diagnostics import selftest_flow as _implementation

sys.modules[__name__] = _implementation
