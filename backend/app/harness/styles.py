"""Compatibilidad con app.skills.styles."""
import sys

from app.skills import styles as _implementation

sys.modules[__name__] = _implementation
