"""Compatibilidad con app.control_plane.permission_card."""
import sys

from app.harness import permission_card as _implementation

sys.modules[__name__] = _implementation
