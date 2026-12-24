"""Compatibilidad con app.platform_support.env."""
import sys

from app.platform_support import env as _implementation

sys.modules[__name__] = _implementation
