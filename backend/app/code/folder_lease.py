"""Compatibilidad con app.execution.folder_lease."""
import sys

from app.execution import folder_lease as _implementation

sys.modules[__name__] = _implementation
