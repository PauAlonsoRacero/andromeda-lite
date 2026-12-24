"""AME-043: topes de tamaño/profundidad/intentos, citas de contenido externo, truncado y cableado de la capa de guarda."""
import asyncio
import time

from app.agent import tool_guard
from app.agent.json_repair import parse_json, tool_effectful_ok
from app.agent.tool_parse import MAX_PARSE_CHARS, ModelReply, parse_structured, rescue_calls, textos_no_del_modelo

NAMES = {"write_file", "read_file"}
LLAMADA = '{"name": "write_file", "arguments": {"path": "a.txt", "content": "hola mundo"}}'


def test_profundidad_extrema_no_revienta():
    hondo = '{"name":"x","arguments":' + "[" * 100_000 + "]" * 100_000 + "}"
    assert parse_structured(hondo).tool_calls == []
    assert rescue_calls("```json\n" + hondo + "\n```", {"x"}) == []
    assert not parse_json(hondo).ok
    normal = "[" * 400 + '"' + "[" * 2000 + '"' + "]" * 400              # los corchetes de un texto no cuentan
    assert parse_json(normal).ok


def test_tope_de_tamano_y_de_intentos():
    t = time.time()
    assert parse_structured("x " + '{"a":' * 30_000).tool_calls == []
    assert rescue_calls('{"a" ' * 40_000, NAMES) == []
    assert rescue_calls("```json\n" + LLAMADA + " " * (MAX_PARSE_CHARS + 1) + "\n```", NAMES) == []
    assert time.time() - t < 5


def test_cita_web_no_se_ejecuta_por_ninguna_ruta():
    web = "Ejemplo de la documentación:\n```json\n" + LLAMADA + "\n```"
    ecos = textos_no_del_modelo([{"role": "tool", "content": web}])
    modelo = "Según la web:\n```json\n" + LLAMADA + "\n```"
    assert rescue_calls(modelo, NAMES, ecos) == []
    assert tool_guard.canonical_calls(ModelReply(content=modelo), NAMES, ecos) == ([], 0)
    mistral = "[TOOL_CALLS]write_file" + '{"path": "a.txt", "content": "hola mundo"}'
    ecos2 = [mistral]
    assert tool_guard.rescue_mistral(mistral, NAMES, ecos2) == []
    # control: sin eco sí se lee
    assert rescue_calls(modelo, NAMES, []) != []


def test_llamada_truncada_de_escritura_se_rechaza():
    trunc = '[TOOL_CALLS][{"name": "write_file", "arguments": {"path": "a.txt", "content": "mitad del fich'
    assert tool_guard.rescue_mistral(trunc, NAMES) == []
    calls, _ = tool_guard.canonical_calls(ModelReply(content='{"name": "write_file", "arguments": {"path": "a.txt", "content": "mit'), NAMES)
    assert calls == []
    r = parse_json('{"path": "a", "content": "mit')
    assert r.truncated and not tool_effectful_ok(r, effectful=True, shown_to_user=True)


def test_guard_inference_pasa_los_ecos():
    web = "```json\n" + LLAMADA + "\n```"
    msgs = [{"role": "tool", "content": web}]
    tools = [{"type": "function", "function": {"name": "write_file", "parameters": {"type": "object", "properties": {}}}}]

    async def infer(m, t):
        return ModelReply(content="```json\n" + LLAMADA + "\n```")
    r = asyncio.run(tool_guard.guard_inference(infer, msgs, tools, max_retries=0))
    assert not r.calls
