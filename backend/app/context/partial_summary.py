"""Compatibilidad con app.harness.partial_summary."""
import sys

from app.harness import partial_summary as _implementation

sys.modules[__name__] = _implementation
