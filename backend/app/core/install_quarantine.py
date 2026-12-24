"""Compatibilidad con app.installation.quarantine."""
import sys

from app.installation import quarantine as _implementation

sys.modules[__name__] = _implementation
