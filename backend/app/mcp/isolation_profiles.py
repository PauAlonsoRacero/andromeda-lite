"""Compatibilidad con app.execution.isolation_profiles."""
import sys

from app.execution import isolation_profiles as _implementation

sys.modules[__name__] = _implementation
