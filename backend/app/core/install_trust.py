"""Compatibilidad con app.installation.trust."""
import sys

from app.installation import trust as _implementation

sys.modules[__name__] = _implementation
