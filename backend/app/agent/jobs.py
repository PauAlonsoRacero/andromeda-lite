"""Ruta compatible para app.control_plane.jobs."""
import sys

from app.control_plane import jobs as _implementation

sys.modules[__name__] = _implementation
