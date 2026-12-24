"""Compatibilidad con app.context.escalation."""
import sys

from app.context import escalation as _implementation

sys.modules[__name__] = _implementation
