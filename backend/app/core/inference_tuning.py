"""Compatibilidad con app.providers.inference_tuning."""
import sys

from app.providers import inference_tuning as _implementation

sys.modules[__name__] = _implementation
