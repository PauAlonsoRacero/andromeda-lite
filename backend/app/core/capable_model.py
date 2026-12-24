"""Compatibilidad con app.providers.capable_model."""
import sys

from app.providers import capable_model as _implementation

sys.modules[__name__] = _implementation
