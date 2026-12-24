"""Compatibilidad con app.platform_support.subprocess."""
import sys

from app.platform_support import subprocess as _implementation

sys.modules[__name__] = _implementation
