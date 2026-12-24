"""Compatibilidad con app.platform_support.fastyaml."""
import sys

from app.platform_support import fastyaml as _implementation

sys.modules[__name__] = _implementation
