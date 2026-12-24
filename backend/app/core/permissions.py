"""Compatibilidad con app.security.permissions."""
import sys

from app.security import permissions as _implementation

sys.modules[__name__] = _implementation
