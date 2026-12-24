"""Compatibilidad con app.security.untrusted_text."""
import sys

from app.security import untrusted_text as _implementation

sys.modules[__name__] = _implementation
