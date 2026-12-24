"""Compatibilidad con app.providers.vision_profile."""
import sys

from app.providers import vision_profile as _implementation

sys.modules[__name__] = _implementation
