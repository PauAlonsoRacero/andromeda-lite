"""Compatibilidad con app.platform_support.timeouts."""
import sys

from app.platform_support import timeouts as _implementation

sys.modules[__name__] = _implementation
