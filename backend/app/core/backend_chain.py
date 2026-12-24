"""Compatibilidad con app.providers.backend_chain."""
import sys

from app.providers import backend_chain as _implementation

sys.modules[__name__] = _implementation
