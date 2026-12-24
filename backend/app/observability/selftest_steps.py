"""Compatibilidad con app.diagnostics.selftest_steps."""
import sys

from app.diagnostics import selftest_steps as _implementation

sys.modules[__name__] = _implementation
