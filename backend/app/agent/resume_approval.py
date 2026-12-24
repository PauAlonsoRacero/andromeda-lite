"""Compatibilidad con app.control_plane.resume_approval."""
import sys

from app.control_plane import resume_approval as _implementation

sys.modules[__name__] = _implementation
