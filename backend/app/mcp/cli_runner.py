"""Compatibilidad con app.execution.cli_runner."""
import sys

from app.execution import cli_runner as _implementation

sys.modules[__name__] = _implementation
