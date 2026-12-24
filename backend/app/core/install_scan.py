"""Compatibilidad con app.installation.scan."""
import sys

from app.installation import scan as _implementation

sys.modules[__name__] = _implementation
