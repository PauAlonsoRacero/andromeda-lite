"""Compatibilidad con app.docspec.pipeline.from_markdown."""
import sys

from app.docspec.pipeline import from_markdown as _implementation

sys.modules[__name__] = _implementation
