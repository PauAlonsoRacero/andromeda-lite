"""Compatibilidad con app.data.backup_crypto."""
import sys

from app.data import backup_crypto as _implementation

sys.modules[__name__] = _implementation
