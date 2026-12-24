"""Compatibilidad con app.execution.specialist_batch."""
import sys

from app.execution import specialist_batch as _implementation

sys.modules[__name__] = _implementation
