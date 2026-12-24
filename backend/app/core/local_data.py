"""Compatibilidad con app.data.local_data."""
import sys

from app.data import local_data as _implementation

sys.modules[__name__] = _implementation
