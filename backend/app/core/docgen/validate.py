"""Compatibilidad con app.docspec.pipeline.validate."""
import sys

from app.docspec.pipeline import validate as _implementation

sys.modules[__name__] = _implementation
