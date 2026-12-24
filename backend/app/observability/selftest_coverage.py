"""Compatibilidad con app.diagnostics.selftest_coverage."""
import sys

from app.diagnostics import selftest_coverage as _implementation

sys.modules[__name__] = _implementation
