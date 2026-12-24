"""Compatibilidad con app.models.gamas."""
import sys

from app.models import gamas as _implementation

sys.modules[__name__] = _implementation
