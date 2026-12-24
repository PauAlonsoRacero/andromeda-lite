"""Compatibilidad con app.control_plane.code_recipes."""
import sys

from app.control_plane import code_recipes as _implementation

sys.modules[__name__] = _implementation
