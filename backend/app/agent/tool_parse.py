"""Compatibilidad con app.providers.tool_parse."""
import sys

from app.providers import tool_parse as _implementation

sys.modules[__name__] = _implementation
