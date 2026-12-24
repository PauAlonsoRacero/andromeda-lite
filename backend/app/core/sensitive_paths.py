"""Compatibilidad con app.security.sensitive_paths."""
import sys

from app.security import sensitive_paths as _implementation

sys.modules[__name__] = _implementation
