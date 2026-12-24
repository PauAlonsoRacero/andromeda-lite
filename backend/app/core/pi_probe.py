"""Compatibilidad con app.security.pi_probe."""
import sys

from app.security import pi_probe as _implementation

sys.modules[__name__] = _implementation
