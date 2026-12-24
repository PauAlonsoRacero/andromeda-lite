"""Compatibilidad con app.control_plane.project_coordination.integration."""
import sys

from app.control_plane.project_coordination import integration as _implementation

sys.modules[__name__] = _implementation
