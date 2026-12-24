"""Compatibilidad con app.providers.health."""
import sys

from app.providers import health as _implementation

sys.modules[__name__] = _implementation
