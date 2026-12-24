"""Compatibilidad con app.security.body_limits."""
import sys

from app.security import body_limits as _implementation

sys.modules[__name__] = _implementation
