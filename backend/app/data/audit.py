"""Compatibilidad con app.platform_support.audit."""
import sys

from app.platform_support import audit as _implementation

sys.modules[__name__] = _implementation
