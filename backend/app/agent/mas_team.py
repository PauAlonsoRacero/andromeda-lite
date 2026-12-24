"""Compatibilidad con app.harness.mas_team."""
import sys

from app.harness import mas_team as _implementation

sys.modules[__name__] = _implementation
