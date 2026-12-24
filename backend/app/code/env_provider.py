"""Compatibilidad con app.execution.code_env_provider."""
import sys

from app.execution import code_env_provider as _implementation

sys.modules[__name__] = _implementation
