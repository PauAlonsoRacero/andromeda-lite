"""Compatibilidad con app.harness.styles."""
import sys

from app.skills import styles as _implementation

sys.modules[__name__] = _implementation
