"""Compatibilidad con app.control_plane.schedule_agent."""
import sys

from app.control_plane import schedule_agent as _implementation

sys.modules[__name__] = _implementation
