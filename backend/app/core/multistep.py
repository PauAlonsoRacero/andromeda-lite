"""Compatibilidad con app.providers.multistep."""
import sys

from app.providers import multistep as _implementation

sys.modules[__name__] = _implementation
