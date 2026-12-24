"""Compatibilidad con app.providers.warmup."""
import sys

from app.providers import warmup as _implementation

sys.modules[__name__] = _implementation
