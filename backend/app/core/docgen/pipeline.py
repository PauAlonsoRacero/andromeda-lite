"""Compatibilidad con app.docspec.pipeline.pipeline."""
import sys

from app.docspec.pipeline import pipeline as _implementation

sys.modules[__name__] = _implementation
