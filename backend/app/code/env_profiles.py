"""Compatibilidad con app.execution.code_env_profiles."""
import sys

from app.execution import code_env_profiles as _implementation

sys.modules[__name__] = _implementation
