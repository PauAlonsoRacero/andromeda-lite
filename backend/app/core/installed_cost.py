"""Compatibilidad con app.installation.cost."""
import sys

from app.installation import cost as _implementation

sys.modules[__name__] = _implementation
