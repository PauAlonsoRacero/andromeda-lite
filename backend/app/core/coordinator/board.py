"""Compatibilidad con app.control_plane.project_coordination.board."""
import sys

from app.control_plane.project_coordination import board as _implementation

sys.modules[__name__] = _implementation
