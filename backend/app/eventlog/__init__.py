"""Registro de eventos inmutable (Fase 0.4): la fuente única de verdad de Progreso, Salidas, Usado, reanudación y deshacer."""
from app.eventlog.store import EventLog, get_eventlog
from app.eventlog.types import EVENT_TYPES, OTEL_GENAI

__all__ = ["EVENT_TYPES", "OTEL_GENAI", "EventLog", "get_eventlog"]
