"""Importación compatible de app.execution.specialists."""
import sys

from app.execution import specialists as _implementation

sys.modules[__name__] = _implementation
