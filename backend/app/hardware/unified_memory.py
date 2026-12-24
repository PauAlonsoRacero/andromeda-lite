"""Compatibilidad con app.providers.unified_memory."""
import sys

from app.providers import unified_memory as _implementation

sys.modules[__name__] = _implementation
