"""Compatibilidad con app.control_plane.agent_rooms."""
import sys

from app.control_plane import agent_rooms as _implementation

sys.modules[__name__] = _implementation
