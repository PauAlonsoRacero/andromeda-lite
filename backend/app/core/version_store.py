"""Compatibilidad con app.data.version_store."""
import sys

from app.data import version_store as _implementation

sys.modules[__name__] = _implementation
