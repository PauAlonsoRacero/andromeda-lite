"""Compatibilidad con app.control_plane.project_coordination.security_gate."""
import sys

from app.control_plane.project_coordination import security_gate as _implementation

sys.modules[__name__] = _implementation
