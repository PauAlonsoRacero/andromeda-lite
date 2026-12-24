"""Compatibilidad con app.providers.model_class."""
import sys

from app.providers import model_class as _implementation

sys.modules[__name__] = _implementation
