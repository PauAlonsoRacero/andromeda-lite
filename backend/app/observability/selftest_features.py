"""Compatibilidad con app.diagnostics.selftest_features."""
import sys

from app.diagnostics import selftest_features as _implementation

sys.modules[__name__] = _implementation
