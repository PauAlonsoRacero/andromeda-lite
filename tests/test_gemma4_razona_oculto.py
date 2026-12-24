"""Gemma 4 en GGUF razona aunque Ollama no lo declare: sin `think: false` podía gastar el tope sin escribir (chat y Code)."""
import pytest

from app.providers import reasoning
from app.providers.inference_backend import OllamaBackend

GGUF = "hf.co/unsloth/gemma-4-E4B-it-GGUF:Q4_K_M"


@pytest.fixture(autouse=True)
def _sin_declarar(monkeypatch):
    monkeypatch.setattr(reasoning, "_DECLARADO", {GGUF.lower(): False})     # lo que contesta /api/show para ese GGUF


@pytest.mark.parametrize("nivel", [None, "low", "mid"])
def test_chat_apaga_el_razonamiento_oculto(nivel):
    assert reasoning.apply({}, GGUF, nivel) == {"think": False}


def test_code_y_agente_tambien():
    body = OllamaBackend("http://127.0.0.1:1", GGUF).build_chat_body([{"role": "user", "content": "hola"}], {"tools": []})
    assert body["think"] is False


@pytest.mark.parametrize("nivel", ["high", "ultra"])
def test_con_potencia_alta_no_se_toca(nivel):
    assert "think" not in reasoning.apply({}, GGUF, nivel)        # pedir `think: true` sin capacidad declarada daría error


@pytest.mark.parametrize("modelo", ["gemma3:4b", "gemma:40b", "llama3.2"])
def test_otros_modelos_igual_que_antes(modelo):
    assert reasoning.apply({}, modelo, "low") == {}
