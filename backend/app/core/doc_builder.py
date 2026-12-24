"""Compatibilidad con app.docspec.builder."""
import sys

from app.docspec import builder as _implementation

sys.modules[__name__] = _implementation
