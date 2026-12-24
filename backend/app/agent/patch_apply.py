"""Ruta compatible para el módulo canónico app.execution.patch_apply."""
import sys

from app.execution import patch_apply as _implementation

sys.modules[__name__] = _implementation
