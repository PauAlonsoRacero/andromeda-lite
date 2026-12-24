"""Compatibilidad con app.security.policy_decl."""
import sys

from app.security import policy_decl as _implementation

sys.modules[__name__] = _implementation
