"""Compatibilidad con app.providers.backend_probes."""
import sys

from app.providers import backend_probes as _implementation

sys.modules[__name__] = _implementation
