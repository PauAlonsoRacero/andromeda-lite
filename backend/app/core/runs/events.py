"""Ruta compatible para app.data.run_events."""
import sys

from app.data import run_events as _implementation

sys.modules[__name__] = _implementation
