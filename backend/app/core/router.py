"""Compatibilidad para el coordinador de consultas de Chat."""
import sys

from app.control_plane import chat as _implementation

sys.modules[__name__] = _implementation
