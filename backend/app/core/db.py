"""Ruta compatible para el módulo canónico app.data.db."""
import sys

from app.data import db as _implementation

sys.modules[__name__] = _implementation
