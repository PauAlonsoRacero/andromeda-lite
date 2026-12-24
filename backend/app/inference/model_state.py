"""Compatibilidad con app.providers.model_state."""
import sys

from app.providers import model_state as _implementation

sys.modules[__name__] = _implementation
