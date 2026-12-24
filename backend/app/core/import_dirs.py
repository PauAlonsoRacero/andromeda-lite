"""Compatibilidad con app.memory.import_dirs."""
import sys

from app.memory import import_dirs as _implementation

sys.modules[__name__] = _implementation
