"""Compatibilidad con app.diagnostics.selftest_seguridad."""
import sys

from app.diagnostics import selftest_seguridad as _implementation

sys.modules[__name__] = _implementation
