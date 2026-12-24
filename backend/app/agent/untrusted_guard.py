"""Compatibilidad con app.security.untrusted_guard."""
import sys

from app.security import untrusted_guard as _implementation

sys.modules[__name__] = _implementation
