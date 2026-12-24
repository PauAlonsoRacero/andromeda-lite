"""Ruta compatible para app.data.run_store."""
import sys

from app.data import run_store as _implementation

sys.modules[__name__] = _implementation
