"""Compatibilidad con app.chats.topic_map."""
import sys

from app.chats import topic_map as _implementation

sys.modules[__name__] = _implementation
