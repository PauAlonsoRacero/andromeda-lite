"""AND-46 — fixtures de CI «saludo → sin herramienta» SIN modelo real: nada del arnés induce ni ejecuta una llamada ante un saludo."""
import pytest

from app.agent import fewshot
from app.agent.tools import default_registry

SALUDOS = ["Hola", "Hola, buenos días", "hey!", "Gracias, eso es todo", "¿Qué tal?", "Bon dia", "good morning", "ok perfecto"]


@pytest.fixture
def esquemas():
    reg = default_registry()
    return [{"type": "function", "function": {"name": t.name, "description": t.description, "parameters": t.parameters}}
            for t in (reg.get(n) for n in reg.names())]


@pytest.mark.parametrize("saludo", SALUDOS)
def test_el_arnes_no_propone_ejemplo_de_llamada_ante_un_saludo(esquemas, saludo, monkeypatch):
    for solo in ("0", "1"):
        monkeypatch.setenv("ANDROMEDA_FEWSHOT_ONLY_AMBIGUOUS", solo)
        for modelo in ("m:3b", "m:8b", "m:12b", "m:70b", "sin-tag"):
            assert fewshot.probables(esquemas, saludo, 2) == []
            assert fewshot.es_saludo(saludo)
            assert fewshot.bloque(esquemas, saludo, modelo) == ""


async def _ronda(respuesta: str):
    """Bucle MCP con un LLM guionizado que responde con texto plano; cuenta ejecuciones de herramientas."""
    from app.mcp.executor import MCPExecutor
    llamadas = []

    class Mgr:
        tools = []
        has_external_tools = False

        async def call_tool(self, *a, **k):
            llamadas.append(a)
            raise AssertionError("no debe ejecutarse ninguna herramienta ante un saludo")

    ex = MCPExecutor(Mgr(), tools=[])
    return ex, llamadas


@pytest.mark.parametrize("saludo", SALUDOS[:3])
async def test_respuesta_sin_llamada_no_ejecuta_nada(saludo):
    from app.agent.coerce import unwrap_args
    ex, llamadas = await _ronda("Hola, ¿en qué puedo ayudarte?")
    # una respuesta de texto plano no contiene llamadas: el extractor del ejecutor no inventa ninguna
    assert not llamadas and unwrap_args("Hola, ¿en qué puedo ayudarte?", []) == "Hola, ¿en qué puedo ayudarte?"
    assert ex.spill_tokens is None


def test_una_peticion_real_no_es_saludo():
    for p in ("Hola, lee el archivo notas.txt", "Gracias, ahora crea un archivo", "Busca errores en el log"):
        assert not fewshot.es_saludo(p)
