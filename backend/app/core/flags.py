"""Compatibilidad con app.platform_support.flags."""
import sys

from app.platform_support import flags as _implementation

sys.modules[__name__] = _implementation
