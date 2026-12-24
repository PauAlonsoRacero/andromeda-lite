"""Un modelo que razona más que el tope de espera sigue vivo: la respuesta no puede salir vacía (medido el 23-dic en incógnito)."""
import asyncio
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace

import httpx
import pytest

from app.execution.specialists import SpecialistProfile
from app.harness import chat_stream
from app.providers import ollama_http


def _linea(**mensaje):
    return (json.dumps({"message": mensaje, "done": False}) + "\n").encode()


async def _razona_y_contesta(pasos, trozo):
    for _ in range(pasos):
        yield trozo
        await asyncio.sleep(0.1)
    yield _linea(content="Respuesta.")
    yield (json.dumps({"message": {"content": ""}, "done": True}) + "\n").encode()


async def _se_cuelga():
    yield _linea(thinking="hmm")
    await asyncio.sleep(30)
    yield b""


def _pedir(monkeypatch, cuerpo, **config):
    transporte = httpx.MockTransport(lambda r: httpx.Response(200, content=cuerpo()))

    @asynccontextmanager
    async def sesion():
        async with httpx.AsyncClient(transport=transporte) as cliente:
            yield cliente

    async def url(actual=None):
        return "http://falso"
    monkeypatch.setattr(ollama_http, "session", sesion)
    monkeypatch.setattr("app.ollama_resolver.resolve_ollama_url", url)
    perfil = SpecialistProfile(id="general", name="G", model_name="gemma4:12b", domain="general", description="", system_prompt="", config={})

    async def todo():
        return [c async for c in chat_stream.staircase_stream(
            [perfil], "hola", {"ollama_url": "http://falso", "timeout": 0.5, "context_budgets": {"gemma4:12b": {"num_ctx": 4096, "motivo": "prueba"}},
                               **config}, "r1")]
    return "".join(c["content"] for c in asyncio.run(asyncio.wait_for(todo(), 10)) if not c["is_final"])


def test_incognito_no_corta_mientras_razona(monkeypatch):
    assert _pedir(monkeypatch, lambda: _razona_y_contesta(12, _linea(thinking="hmm ")), incognito=True) == "Respuesta."


def test_razonamiento_mas_largo_que_lo_que_se_guarda(monkeypatch):
    assert _pedir(monkeypatch, lambda: _razona_y_contesta(12, _linea(thinking="x" * 30_000))) == "Respuesta."


def test_con_conectores_tampoco_corta(monkeypatch):
    herramienta = SimpleNamespace(name="hora", description="", input_schema={}, server_id="s", server="s")
    monkeypatch.setattr("app.models.catalog.supports_tools", lambda m: True)
    monkeypatch.setattr("app.mcp.mode.plan_for_session", lambda *a, **k: ("todas", [herramienta], None))
    gestor = SimpleNamespace(tools=[herramienta], has_external_tools=True)
    assert _pedir(monkeypatch, lambda: _razona_y_contesta(12, _linea(thinking="hmm ")), incognito=True, mcp_manager=gestor) == "Respuesta."


@pytest.mark.parametrize("incognito", [True, False])
def test_un_modelo_colgado_si_se_corta(monkeypatch, incognito):
    assert _pedir(monkeypatch, _se_cuelga, incognito=incognito) == ""
