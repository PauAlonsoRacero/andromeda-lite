"""Compatibilidad con app.security.tool_fingerprint."""
import sys

from app.security import tool_fingerprint as _implementation

sys.modules[__name__] = _implementation
