"""Compatibilidad con app.security.redact."""
import sys

from app.security import redact as _implementation

sys.modules[__name__] = _implementation
