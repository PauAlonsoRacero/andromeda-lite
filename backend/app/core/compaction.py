"""Compatibilidad con app.context.compaction."""
import sys

from app.context import compaction as _implementation

sys.modules[__name__] = _implementation
