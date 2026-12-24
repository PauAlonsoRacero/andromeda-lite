"""Ruta compatible para app.execution.edit_apply."""
import sys

from app.execution import edit_apply as _implementation

sys.modules[__name__] = _implementation
