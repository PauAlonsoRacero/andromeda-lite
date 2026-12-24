"""Compatibilidad con app.security.secrets_store."""
import sys

from app.security import secrets_store as _implementation

sys.modules[__name__] = _implementation
