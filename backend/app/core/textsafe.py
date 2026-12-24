"""Compatibilidad con app.security.textsafe."""
import sys

from app.security import textsafe as _implementation

sys.modules[__name__] = _implementation
