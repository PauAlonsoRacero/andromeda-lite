"""Compatibilidad con app.harness.subagent_files."""
import sys

from app.harness import subagent_files as _implementation

sys.modules[__name__] = _implementation
