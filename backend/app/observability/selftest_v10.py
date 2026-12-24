"""Compatibilidad con app.diagnostics.selftest_v10."""
import sys

from app.diagnostics import selftest_v10 as _implementation

sys.modules[__name__] = _implementation
