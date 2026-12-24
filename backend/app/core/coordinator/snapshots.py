"""Compatibilidad con app.control_plane.project_coordination.snapshots."""
import sys

from app.control_plane.project_coordination import snapshots as _implementation

sys.modules[__name__] = _implementation
