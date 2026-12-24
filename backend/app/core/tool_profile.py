"""Compatibilidad con app.providers.tool_profile."""
import sys

from app.providers import tool_profile as _implementation

sys.modules[__name__] = _implementation
