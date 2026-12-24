"""Compatibilidad con app.security.plain_rules."""
import sys

from app.security import plain_rules as _implementation

sys.modules[__name__] = _implementation
