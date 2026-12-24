"""Compatibilidad con app.control_plane.project_coordination.store."""
import sys

from app.control_plane.project_coordination import store as _implementation

sys.modules[__name__] = _implementation
