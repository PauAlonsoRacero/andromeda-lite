"""Compatibilidad con app.control_plane.schedule_store."""
import sys

from app.control_plane import schedule_store as _implementation

sys.modules[__name__] = _implementation
