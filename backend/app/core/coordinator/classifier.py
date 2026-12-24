"""Compatibilidad con app.control_plane.project_coordination.classifier."""
import sys

from app.control_plane.project_coordination import classifier as _implementation

sys.modules[__name__] = _implementation
