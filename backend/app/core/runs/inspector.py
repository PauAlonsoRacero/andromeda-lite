"""Compatibilidad con app.control_plane.run_inspector."""
import sys

from app.control_plane import run_inspector as _implementation

sys.modules[__name__] = _implementation
