"""Ruta compatible para app.providers.gateway."""
import sys

from app.providers import gateway as _implementation

sys.modules[__name__] = _implementation
