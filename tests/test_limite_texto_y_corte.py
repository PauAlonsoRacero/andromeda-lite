"""23-dic: el tope de texto del chat es la ventana del modelo, y una respuesta cortada se marca para avisar."""
from __future__ import annotations

import json
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

from app.context import turn_budget
from app.providers import ollama_wire, single_model

RAZONA, NO_RAZONA = "qwen3.5:9b", "llama3.2:3b"


@pytest.fixture(autouse=True)
def _sin_ajustes(monkeypatch, tmp_path):
    from app.platform_support import paths
    monkeypatch.setattr(paths, "data_dir", lambda: tmp_path)
    for v in ("ANDROMEDA_NUM_PREDICT", "ANDROMEDA_NUM_CTX"):
        monkeypatch.delenv(v, raising=False)


def _tope(level: str | None, *, num_ctx: int = 65536, pedido: int | None = None) -> int:
    payload = {"model": RAZONA, "messages": [{"role": "user", "content": "hola"}], "options": {"num_predict": pedido}}
    turn_budget.apply_payload(payload, {"num_ctx": num_ctx, "level": level}, dynamic=bool(level))
    return payload["options"]["num_predict"]


@pytest.mark.parametrize("num_ctx", [4096, 65536, 262144])
def test_el_limite_es_lo_que_cabe_en_la_ventana_de_cada_modelo(num_ctx):
    assert num_ctx - 10 < _tope("ultra", num_ctx=num_ctx) < num_ctx


def test_un_tope_pedido_o_de_ajustes_se_respeta(monkeypatch):
    assert _tope("low", pedido=500) == 500
    monkeypatch.setenv("ANDROMEDA_NUM_PREDICT", "4000")
    assert _tope("ultra") == 4000
    monkeypatch.setenv("ANDROMEDA_NUM_PREDICT", "0")
    assert _tope("ultra") > 60000


@pytest.mark.parametrize(("motivo", "marca"), [("length", "length"), ("loop", "loop"), ("stop", None)])
async def test_una_respuesta_cortada_se_marca_en_el_final(monkeypatch, motivo, marca):
    from app.harness import chat_stream

    lineas = [{"message": {"content": "Hola"}, "done": False},
              {"message": {"content": ""}, "done": True, "done_reason": motivo, "prompt_eval_count": 5, "eval_count": 9}]

    class Resp:
        status_code = 200

        def raise_for_status(self):
            return None

        async def aiter_lines(self):
            for x in lineas:
                yield json.dumps(x)

        async def aiter_bytes(self):
            for x in lineas:
                yield (json.dumps(x) + "\n").encode()

    @asynccontextmanager
    async def stream(*a, **k):
        yield Resp()

    async def resolver(url):
        return url

    @asynccontextmanager
    async def turno(*a, **k):
        yield

    monkeypatch.setattr(ollama_wire, "stream", stream)
    monkeypatch.setattr("app.ollama_resolver.resolve_ollama_url", resolver)
    monkeypatch.setattr(single_model, "generation_slot", turno)
    esp = SimpleNamespace(id="general", model_name=NO_RAZONA, system_prompt="", name="General")
    cfg = {"ollama_url": "http://127.0.0.1:9", "power_level": "low", "context_budgets": {
        NO_RAZONA: {"num_ctx": 8192, "motivo": "", "model": NO_RAZONA, "level": "low", "memory_gb": 16.0,
                    "model_max_ctx": 8192, "fit_ctx": 8192}}}
    trozos = [c async for c in chat_stream.staircase_stream([esp], "hola", cfg, "r1")]
    assert "Hola" in "".join(c["content"] for c in trozos)
    assert trozos[-1]["metadata"]["usage"].get("truncated") == marca
