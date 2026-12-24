"""Compatibilidad con app.providers.reasoning."""
import sys

from app.providers import reasoning as _implementation

sys.modules[__name__] = _implementation
