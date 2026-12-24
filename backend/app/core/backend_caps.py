"""Compatibilidad con app.providers.backend_caps."""
import sys

from app.providers import backend_caps as _implementation

sys.modules[__name__] = _implementation
