"""Importación compatible de app.harness.chat_stream."""
import sys

from app.harness import chat_stream as _implementation

sys.modules[__name__] = _implementation
