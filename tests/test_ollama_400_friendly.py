"""HTTP 400 de Ollama: mensaje claro con el motivo real, y reintento sin campos opcionales que el servidor rechaza."""
import asyncio

import httpx
import pytest

from app.inference.backend import OllamaBackend, OllamaRequestError, explain_error
from tests.test_inference_141 import OK, FakeClient, fake  # noqa: F401


def run(c):
    return asyncio.run(c)


@pytest.mark.parametrize("txt,frag", [
    ("registry.ollama.ai/library/gemma3:1b does not support tools", "no admite herramientas"),
    ("\"x\" does not support thinking", "razonamiento"),
    ("this model does not support images", "imágenes"),
    ("model 'foo' not found", "no tiene el modelo"),
    ("invalid option value", "rechazó la petición (HTTP 400): invalid option value"),
])
def test_explain_error(txt, frag):
    assert frag in explain_error(404 if "not found" in txt else 400, txt, "m")


def test_un_400_desconocido_lleva_el_motivo_de_ollama_y_sigue_siendo_httpstatuserror(fake):  # noqa: F811
    fake.respuestas = [(400, {"error": "invalid tool schema"})]
    with pytest.raises(OllamaRequestError) as e:
        run(OllamaBackend("http://x", "m").chat([], {}))
    assert isinstance(e.value, httpx.HTTPStatusError) and "invalid tool schema" in str(e.value)
    assert "developer.mozilla.org" not in str(e.value)


def test_si_ollama_rechaza_un_campo_opcional_se_reintenta_una_vez_sin_el(fake):  # noqa: F811
    fake.respuestas = [(400, {"error": "json: unknown field \"shift\""}), OK]
    r = run(OllamaBackend("http://x", "m").chat([], {}))
    assert r.content == "hola" and len(fake.peticiones) == 2
    assert "shift" in fake.peticiones[0][1] and "shift" not in fake.peticiones[1][1]


def test_sin_pista_en_el_error_no_se_reintenta(fake):  # noqa: F811
    fake.respuestas = [(400, {"error": "boom"})]
    with pytest.raises(OllamaRequestError):
        run(OllamaBackend("http://x", "m").chat([], {}))
    assert len(fake.peticiones) == 1
