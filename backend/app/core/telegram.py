"""Compatibilidad con app.control_plane.telegram."""
import sys

from app.control_plane import telegram as _implementation

sys.modules[__name__] = _implementation
