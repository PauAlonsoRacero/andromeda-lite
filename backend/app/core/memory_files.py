"""Compatibilidad con app.memory.files."""
import sys

from app.memory import files as _implementation

sys.modules[__name__] = _implementation
