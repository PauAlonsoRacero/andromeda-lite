"""Compatibilidad con app.harness.code_pair."""
import sys

from app.harness import code_pair as _implementation

sys.modules[__name__] = _implementation
