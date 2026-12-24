"""Compatibilidad con app.control_plane.mcp_catalog."""
import sys

from app.control_plane import mcp_catalog as _implementation

sys.modules[__name__] = _implementation
