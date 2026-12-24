"""Compatibilidad con app.observability.activity."""
import sys

from app.observability import activity as _implementation

sys.modules[__name__] = _implementation
