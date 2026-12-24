"""Contrato de inferencia (Fase 0.3): el agente habla con un `InferenceBackend`, no con Ollama directamente."""
from app.providers.inference_backend import ContextOverflow, InferenceBackend, OllamaBackend, strict_context_enabled

__all__ = ["ContextOverflow", "InferenceBackend", "OllamaBackend", "strict_context_enabled"]
