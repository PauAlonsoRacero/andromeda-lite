"""Compatibilidad con app.providers.tool_capabilities."""
import sys

from app.providers import tool_capabilities as _implementation

sys.modules[__name__] = _implementation
