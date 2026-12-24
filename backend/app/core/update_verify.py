"""Compatibilidad con app.security.update_verify."""
import sys

from app.security import update_verify as _implementation

sys.modules[__name__] = _implementation
