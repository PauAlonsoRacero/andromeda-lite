"""Compatibilidad con app.security.commitments."""
import sys

from app.security import commitments as _implementation

sys.modules[__name__] = _implementation
