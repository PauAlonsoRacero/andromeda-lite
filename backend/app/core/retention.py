"""Compatibilidad con app.data.retention."""
import sys

from app.data import retention as _implementation

sys.modules[__name__] = _implementation
