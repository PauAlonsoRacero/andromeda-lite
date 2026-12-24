"""Compatibilidad con app.docspec.pipeline.qa."""
import sys

from app.docspec.pipeline import qa as _implementation

sys.modules[__name__] = _implementation
