"""Compatibilidad con app.security.netpolicy."""
import sys

from app.security import netpolicy as _implementation

sys.modules[__name__] = _implementation
