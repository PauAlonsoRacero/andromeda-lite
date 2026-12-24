"""Compatibilidad con app.data.backup."""
import sys

from app.data import backup as _implementation

sys.modules[__name__] = _implementation
