"""1.2 · el agente con un servidor local compatible con OpenAI (llama.cpp, MLX, LM Studio…). El recorrido entero va en test_environments_e2e."""
from __future__ import annotations

import asyncio
import importlib
import sys
from pathlib import Path

import pytest

from app.providers.compat_chat import local_compat_chat, openai_messages

sys.path.insert(0, str(Path(__file__).parent / "e2e"))
from fake_compat import llama, motor as _motor  # noqa: E402


def test_historial_a_la_forma_de_openai():
    r = openai_messages([{"role": "system", "content": "s"},
                         {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "a", "arguments": {"x": "ñ"}}}, {"function": {"name": "b", "arguments": {}}}]},
                         {"role": "tool", "name": "b", "content": "2"}, {"role": "tool", "name": "a", "content": "1"}, {"role": "tool", "name": "z", "content": "3"},
                         {"role": "user", "content": "mira", "images": ["QUJD"]}])
    ids = [c["id"] for c in r[1]["tool_calls"]]
    assert len(set(ids)) == 2 and r[1]["tool_calls"][0]["function"]["arguments"] == '{"x": "ñ"}'
    assert [r[2]["tool_call_id"], r[3]["tool_call_id"]] == [ids[1], ids[0]]
    assert r[4]["role"] == "user" and "3" in r[4]["content"]                       # huérfano: no se manda un «tool» que el servidor rechazaría
    assert r[5]["content"][1]["image_url"]["url"].startswith("data:image/png;base64,")


@pytest.fixture
def motor(tmp_path, monkeypatch):
    with _motor() as m:
        monkeypatch.setenv("ANDROMEDA_PROVIDERS_CONFIG", str(m.config(tmp_path / "providers.yaml")))
        monkeypatch.setattr(importlib.import_module("app.providers.registry"), "_REG", None)
        yield m


def test_solo_servidores_de_esta_maquina(motor):
    assert local_compat_chat("mlx/qwen") and local_compat_chat("qwen")
    assert local_compat_chat("nube/grande") is None and local_compat_chat("gemma4:12b") is None


def test_herramienta_y_texto(motor):
    from app.providers.gateway import make_chat
    chat = make_chat("http://127.0.0.1:9", "mlx/qwen", options={"num_ctx": 8192, "temperature": 0.1})
    motor.cola += [llama("leer", {"id": 1}), "<think>uf</think>Hola"]
    r = asyncio.run(chat([{"role": "user", "content": "x"}], {"tools": [{"type": "function", "function": {"name": "leer", "parameters": {}}}]}))
    assert r.tool_calls == [{"name": "leer", "arguments": {"id": 1}}]
    trozos = []
    r = asyncio.run(chat([{"role": "user", "content": "x"}], {"on_delta": trozos.append}))
    assert r.content == "Hola" and trozos == ["Hola"] and "num_ctx" not in motor.vistos[1] and motor.vistos[1]["model"] == "qwen"
