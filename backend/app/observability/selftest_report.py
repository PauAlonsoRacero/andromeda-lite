"""Compatibilidad con app.diagnostics.selftest_report."""
import sys

from app.diagnostics import selftest_report as _implementation

sys.modules[__name__] = _implementation
