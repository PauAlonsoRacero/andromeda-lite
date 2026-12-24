"""Compatibilidad con app.control_plane.daily_report."""
import sys

from app.control_plane import daily_report as _implementation

sys.modules[__name__] = _implementation
