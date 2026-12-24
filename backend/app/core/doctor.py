"""Compatibilidad con app.control_plane.doctor."""
import sys

from app.control_plane import doctor as _implementation

sys.modules[__name__] = _implementation
