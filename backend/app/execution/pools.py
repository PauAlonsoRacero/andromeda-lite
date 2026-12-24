"""Compatibilidad con app.platform_support.pools."""
import sys

from app.platform_support import pools as _implementation

sys.modules[__name__] = _implementation
