"""Compatibilidad con app.providers.output_ai."""
import sys

from app.providers import output_ai as _implementation

sys.modules[__name__] = _implementation
