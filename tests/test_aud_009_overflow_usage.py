"""AUD-009: clasificación de desbordamiento sin falsos positivos por la palabra «context» y uso con campos del proveedor."""
import asyncio

import httpx
import pytest

from app.inference import backend as be


def _r(msg, status=400):
    return httpx.Response(status, json={"error": msg})


@pytest.mark.parametrize("msg", ["the input length exceeds the context length", "prompt too long; exceeded max context length by 10 tokens",
                                 "input length 40000 exceeds num_ctx 32768", "context window exceeded"])
def test_desbordamiento_real(msg):
    assert be._is_overflow(_r(msg))


@pytest.mark.parametrize("msg", ['json: unknown field "context"', "invalid option: context", "maximum number of tools is 128",
                                 "model does not support the context parameter", "bad request: maximum"])
def test_error_de_campo_no_es_desbordamiento(msg):
    assert not be._is_overflow(_r(msg))


def test_usage_registra_campos_del_proveedor(monkeypatch):
    data = {"message": {"content": "hola"}, "done": True, "done_reason": "length", "prompt_eval_count": 100,
            "prompt_eval_cached_count": 60, "eval_count": 5, "campo_nuevo": 1}

    class _C:
        async def post(self, *a, **k):
            return httpx.Response(200, json=data)

    class _S:
        async def __aenter__(self): return _C()
        async def __aexit__(self, *a): return False

    from app.inference import ollama_http, single_model

    async def _ensure(*a, **k): return None
    monkeypatch.setattr(single_model, "ensure", _ensure)
    monkeypatch.setattr(ollama_http, "session", lambda: _S())
    b = be.OllamaBackend("http://x:1", "m") if hasattr(be, "OllamaBackend") else None
    assert b is not None
    u = asyncio.run(b.chat([{"role": "user", "content": "x"}], {})).usage
    assert u["done_reason"] == "length" and u["prompt_eval_cached_count"] == 60 and u["prompt_eval_count"] == 100
    assert "campo_nuevo" not in u
