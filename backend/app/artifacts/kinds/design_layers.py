"""Compatibilidad con app.environments.layers."""
import sys

from app.environments import layers as _implementation

sys.modules[__name__] = _implementation
