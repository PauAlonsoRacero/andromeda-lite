"""Compatibilidad con app.docspec.pipeline.render."""
import sys

from app.docspec.pipeline import render as _implementation

sys.modules[__name__] = _implementation
