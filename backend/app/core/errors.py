"""Compatibilidad con app.security.errors."""
import sys

from app.security import errors as _implementation

sys.modules[__name__] = _implementation
