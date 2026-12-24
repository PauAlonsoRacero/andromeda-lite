"""Compatibilidad con app.providers.memory_profile."""
import sys

from app.providers import memory_profile as _implementation

sys.modules[__name__] = _implementation
