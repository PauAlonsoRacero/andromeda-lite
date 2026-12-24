"""Compatibilidad con app.providers.output_filters."""
import sys

from app.providers import output_filters as _implementation

sys.modules[__name__] = _implementation
