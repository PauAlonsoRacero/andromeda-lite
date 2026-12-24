"""Compatibilidad con app.platform_support.text_encoding."""
import sys

from app.platform_support import text_encoding as _implementation

sys.modules[__name__] = _implementation
