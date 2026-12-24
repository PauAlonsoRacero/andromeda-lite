"""Compatibilidad con app.providers.gen_limits."""
import sys

from app.providers import gen_limits as _implementation

sys.modules[__name__] = _implementation
