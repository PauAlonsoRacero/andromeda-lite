"""Compatibilidad con app.providers.tool_reliability."""
import sys

from app.providers import tool_reliability as _implementation

sys.modules[__name__] = _implementation
