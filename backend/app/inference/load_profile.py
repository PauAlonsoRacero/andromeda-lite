"""Compatibilidad con app.providers.load_profile."""
import sys

from app.providers import load_profile as _implementation

sys.modules[__name__] = _implementation
