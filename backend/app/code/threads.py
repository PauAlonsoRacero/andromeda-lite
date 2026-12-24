"""Compatibilidad con app.control_plane.code_threads."""
import sys

from app.control_plane import code_threads as _implementation

sys.modules[__name__] = _implementation
