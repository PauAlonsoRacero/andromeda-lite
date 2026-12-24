"""Compatibilidad con app.control_plane.tool_registry."""
import sys

from app.control_plane import tool_registry as _implementation

sys.modules[__name__] = _implementation
