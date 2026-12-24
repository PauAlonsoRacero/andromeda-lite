"""Compatibilidad con app.execution.code_project_env."""
import sys

from app.execution import code_project_env as _implementation

sys.modules[__name__] = _implementation
