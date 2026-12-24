"""Compatibilidad con app.control_plane.project_coordination.coordinator."""
import sys

from app.control_plane.project_coordination import coordinator as _implementation

sys.modules[__name__] = _implementation
