"""Compatibilidad con app.control_plane.permission_matrix."""
import sys

from app.control_plane import permission_matrix as _implementation

sys.modules[__name__] = _implementation
