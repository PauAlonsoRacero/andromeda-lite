"""Compatibilidad con app.harness.review_skills."""
import sys

from app.harness import review_skills as _implementation

sys.modules[__name__] = _implementation
