"""Compatibilidad con app.control_plane.console."""
import sys

from app.control_plane import console as _implementation

sys.modules[__name__] = _implementation
