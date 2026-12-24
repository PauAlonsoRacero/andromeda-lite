"""Compatibilidad con app.providers.family_profile."""
import sys

from app.providers import family_profile as _implementation

sys.modules[__name__] = _implementation
