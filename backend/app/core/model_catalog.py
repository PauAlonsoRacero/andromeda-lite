"""Compatibilidad con app.models.catalog."""
import sys

from app.models import catalog as _implementation

sys.modules[__name__] = _implementation
