"""Compatibilidad con app.providers.backend_iface."""
import sys

from app.providers import backend_iface as _implementation

sys.modules[__name__] = _implementation
