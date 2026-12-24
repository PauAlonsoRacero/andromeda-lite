"""Compatibilidad con app.providers.tool_arguments."""
import sys

from app.providers import tool_arguments as _implementation

sys.modules[__name__] = _implementation
