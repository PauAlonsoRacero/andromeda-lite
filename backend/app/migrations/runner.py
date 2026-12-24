"""Compatibilidad con app.data.migration_runner."""
import sys

from app.data import migration_runner as _implementation

sys.modules[__name__] = _implementation
