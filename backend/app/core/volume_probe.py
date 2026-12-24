"""Compatibilidad con app.platform_support.volume_probe."""
import sys

from app.platform_support import volume_probe as _implementation

sys.modules[__name__] = _implementation
