"""Compatibilidad con app.harness.skill_tools."""
import sys

from app.harness import skill_tools as _implementation

sys.modules[__name__] = _implementation
