"""Ruta compatible para el módulo canónico app.harness.query_loop."""
import sys

from app.harness import query_loop as _implementation

sys.modules[__name__] = _implementation
