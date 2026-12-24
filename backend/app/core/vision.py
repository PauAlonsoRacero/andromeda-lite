"""Compatibilidad con app.providers.vision."""
import sys

from app.providers import vision as _implementation

sys.modules[__name__] = _implementation
