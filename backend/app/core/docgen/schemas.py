"""Compatibilidad con app.docspec.pipeline.schemas."""
import sys

from app.docspec.pipeline import schemas as _implementation

sys.modules[__name__] = _implementation
