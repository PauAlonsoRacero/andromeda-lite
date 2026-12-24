"""Compatibilidad con app.importers.preview."""
import sys

from app.importers import preview as _implementation

sys.modules[__name__] = _implementation
