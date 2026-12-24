"""Compatibilidad con app.providers.backend_profiles."""
import sys

from app.providers import backend_profiles as _implementation

sys.modules[__name__] = _implementation
