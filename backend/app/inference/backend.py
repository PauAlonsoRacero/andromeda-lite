"""Compatibilidad con app.providers.inference_backend."""
import sys

from app.providers import inference_backend as _implementation

sys.modules[__name__] = _implementation
