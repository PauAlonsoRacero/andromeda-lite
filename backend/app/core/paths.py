"""Compatibilidad con app.platform_support.paths."""
import sys

from app.platform_support import paths as _implementation

sys.modules[__name__] = _implementation
