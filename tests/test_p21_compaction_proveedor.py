"""P21 (bloque compactación): el resumen pasa por la capa de proveedores y conserva el respaldo extractivo."""
import asyncio

from app.core import compaction as c
from app.providers.base import ChatResult, ProviderError


class _P:
    kind = "ollama"

    def __init__(self, r):
        self.r, self.calls = r, []

    async def chat(self, model, messages, **kw):
        self.calls.append((model, kw))
        if isinstance(self.r, Exception):
            raise self.r
        return self.r




def _R():
    import importlib
    return importlib.import_module("app.providers.gateway")


def test_resumen_usa_el_proveedor(monkeypatch):
    p = _P(ChatResult(content="  resumen corto  "))
    monkeypatch.setattr(_R(), "provider_for", lambda m, u: (p, m))
    out = asyncio.run(c._llm_summary([{"role": "user", "content": "hola"}], "http://127.0.0.1:11434", "m"))
    assert out == "resumen corto" and p.calls[0][1]["options"]["num_predict"] == 300


def test_proveedor_caido_devuelve_none_y_no_lanza(monkeypatch):
    monkeypatch.setattr(_R(), "provider_for", lambda m, u: (_P(ProviderError("caído")), m))
    assert asyncio.run(c._llm_summary([{"role": "user", "content": "hola"}], "http://x", "m")) is None
    assert asyncio.run(c._llm_summary([], "", "")) is None
