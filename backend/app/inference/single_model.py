"""Compatibilidad con app.providers.single_model."""
import sys

from app.providers import single_model as _implementation

sys.modules[__name__] = _implementation
