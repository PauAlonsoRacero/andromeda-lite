"""Compatibilidad con app.platform_support.footprint."""
import sys

from app.platform_support import footprint as _implementation

sys.modules[__name__] = _implementation
