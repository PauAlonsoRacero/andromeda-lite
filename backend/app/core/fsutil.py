"""Compatibilidad con app.platform_support.fsutil."""
import sys

from app.platform_support import fsutil as _implementation

sys.modules[__name__] = _implementation
