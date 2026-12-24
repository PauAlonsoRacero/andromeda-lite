"""Compatibilidad con app.data.install_manifest."""
import sys

from app.data import install_manifest as _implementation

sys.modules[__name__] = _implementation
