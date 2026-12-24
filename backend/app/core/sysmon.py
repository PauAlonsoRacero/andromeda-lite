"""Compatibilidad con app.hardware.sysmon."""
import sys

from app.hardware import sysmon as _implementation

sys.modules[__name__] = _implementation
