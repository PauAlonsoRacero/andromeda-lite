"""Compatibilidad con app.security.credentials."""
import sys

from app.security import credentials as _implementation

sys.modules[__name__] = _implementation
