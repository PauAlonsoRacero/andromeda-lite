"""Compatibilidad con app.execution.actions_schema."""
import sys

from app.execution import actions_schema as _implementation

sys.modules[__name__] = _implementation
