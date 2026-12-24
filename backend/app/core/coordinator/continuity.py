"""Compatibilidad con app.control_plane.project_coordination.continuity."""
import sys

from app.control_plane.project_coordination import continuity as _implementation

sys.modules[__name__] = _implementation
