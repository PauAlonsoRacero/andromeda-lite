"""Compatibilidad con app.harness.conventions."""
import sys

from app.memory import conventions as _implementation

sys.modules[__name__] = _implementation
