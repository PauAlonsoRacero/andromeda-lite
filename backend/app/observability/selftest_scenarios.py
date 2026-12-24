"""Compatibilidad con app.diagnostics.selftest_scenarios."""
import sys

from app.diagnostics import selftest_scenarios as _implementation

sys.modules[__name__] = _implementation
