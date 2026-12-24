"""Compatibilidad con app.models.recommend."""
import sys

from app.models import recommend as _implementation

sys.modules[__name__] = _implementation
