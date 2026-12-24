"""Compatibilidad con app.providers.prefix_telemetry."""
import sys

from app.providers import prefix_telemetry as _implementation

sys.modules[__name__] = _implementation
