"""Compatibilidad con app.platform_support.security_settings."""
import sys

from app.platform_support import security_settings as _implementation

sys.modules[__name__] = _implementation
