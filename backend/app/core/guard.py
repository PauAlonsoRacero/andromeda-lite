"""Compatibilidad con app.security.guard."""
import sys

from app.security import guard as _implementation

sys.modules[__name__] = _implementation
