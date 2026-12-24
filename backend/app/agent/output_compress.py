"""Compatibilidad con app.execution.output_compress."""
import sys

from app.execution import output_compress as _implementation

sys.modules[__name__] = _implementation
