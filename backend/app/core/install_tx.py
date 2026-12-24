"""Compatibilidad con app.installation.transactions."""
import sys

from app.installation import transactions as _implementation

sys.modules[__name__] = _implementation
