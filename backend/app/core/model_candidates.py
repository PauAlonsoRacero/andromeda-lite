"""Compatibilidad con app.models.candidates."""
import sys

from app.models import candidates as _implementation

sys.modules[__name__] = _implementation
