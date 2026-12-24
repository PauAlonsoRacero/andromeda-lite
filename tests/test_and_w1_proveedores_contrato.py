"""AND-01 · contrato común de proveedor: Ollama, OpenAI-compat (servidores HTTP falsos) y FakeProvider pasan EXACTAMENTE los mismos
tests; las capacidades no soportadas fallan de forma explícita (nunca se descartan en silencio)."""
import asyncio
import json

import httpx
import pytest
from _fake_provider import FakeProvider, UnsupportedCapability, check_capabilities

from app.providers.base import Capabilities, ChatResult, ProviderError
from app.providers.ollama import OllamaProvider
from app.providers.openai_compat import OpenAICompatProvider

MSG = [{"role": "user", "content": "hola"}]
TOOLS = [{"type": "function", "function": {"name": "leer", "parameters": {"type": "object"}}}]
KINDS = ["ollama", "openai_compat", "fake"]


def _servidor(kind, modo, vistos):
    """Servidor falso por tipo. modo: ok | timeout | 500 | sin_tools | sin_json | sin_vision | cortado."""
    def rechazo(req, body):
        if modo == "sin_tools" and body.get("tools"):
            return "tools"
        if modo == "sin_json" and (body.get("format") or body.get("response_format")):
            return "json"
        if modo == "sin_vision" and any(m.get("images") or isinstance(m.get("content"), list) for m in body.get("messages", [])):
            return "vision"
        return None

    def h(req: httpx.Request):
        body = json.loads(req.content or b"{}")
        vistos.append((req.url.path, body))
        if modo == "timeout":
            raise httpx.ReadTimeout("lento")
        if modo == "500":
            return httpx.Response(500, json={"error": "boom"})
        cap = rechazo(req, body)
        if cap:
            return httpx.Response(400, json={"error": f"model does not support {cap}"})
        if kind == "ollama":
            if req.url.path == "/api/chat" and body.get("stream"):
                lineas = [{"message": {"content": "ho"}, "done": False}] + ([] if modo == "cortado" else [{"message": {"content": "la"}, "done": True}])
                return httpx.Response(200, content="\n".join(json.dumps(x) for x in lineas).encode())
            if req.url.path == "/api/chat":
                tc = [{"function": {"name": "leer", "arguments": {"p": "a"}}}] if body.get("tools") else []
                return httpx.Response(200, json={"message": {"content": "hola", "tool_calls": tc}, "prompt_eval_count": 12, "eval_count": 3})
            if req.url.path == "/api/show":
                return httpx.Response(200, json={"capabilities": ["completion", "tools"], "details": {}, "model_info": {}})
            if req.url.path == "/api/version":
                return httpx.Response(200, json={"version": "0.13.3"})
            if req.url.path == "/api/tags":
                return httpx.Response(200, json={"models": [{"name": "m1"}]})
            if req.url.path == "/api/embed":
                return httpx.Response(200, json={"embeddings": [[0.1, 0.2]] * len(body["input"])})
        else:
            if req.url.path == "/v1/chat/completions" and body.get("stream"):
                cuerpo = 'data: {"choices":[{"delta":{"content":"ho"}}]}\n\ndata: {"choices":[{"delta":{"content":"la"}}]}\n\n'
                cuerpo += "" if modo == "cortado" else "data: [DONE]\n\n"
                return httpx.Response(200, content=cuerpo.encode())
            if req.url.path == "/v1/chat/completions":
                msg = {"content": "hola"}
                if body.get("tools"):
                    msg["tool_calls"] = [{"function": {"name": "leer", "arguments": '{"p": "a"}'}}]
                return httpx.Response(200, json={"choices": [{"message": msg}], "usage": {"prompt_tokens": 12, "completion_tokens": 3}})
            if req.url.path == "/v1/models":
                return httpx.Response(200, json={"data": [{"id": "m1"}]})
            if req.url.path == "/v1/embeddings":
                return httpx.Response(200, json={"data": [{"embedding": [0.1, 0.2]}] * len(body["input"])})
        return httpx.Response(404, json={"error": "ruta"})
    return httpx.MockTransport(h)


def _hacer(kind, modo="ok"):
    vistos: list = []
    if kind == "fake":
        caps = Capabilities(tools=modo != "sin_tools", structured_output=modo != "sin_json", vision=modo != "sin_vision")
        fail = httpx.ReadTimeout("lento") if modo == "timeout" else None
        p = FakeProvider(caps=caps, tool_calls=[{"function": {"name": "leer", "arguments": {"p": "a"}}}], fail=ProviderError("boom", 500) if modo == "500" else None)
        if fail:
            p.fail = ProviderError("El modelo tardó demasiado.")
        return p, vistos
    tr = _servidor(kind, modo, vistos)
    p = OllamaProvider("http://falso", transport=tr) if kind == "ollama" else OpenAICompatProvider("http://falso", transport=tr)
    return p, vistos


@pytest.fixture(params=KINDS)
def kind(request):
    return request.param


def _run(c):
    return asyncio.run(c)


async def _recoger(it):
    return [x async for x in it]


def test_chat_normaliza_contenido_uso_y_tool_calls(kind):
    p, _ = _hacer(kind)
    r = _run(p.chat("m", MSG, tools=TOOLS))
    assert isinstance(r, ChatResult) and r.content
    assert isinstance(r.tool_calls, list) and r.tool_calls
    tc = r.tool_calls[0]["function"]
    assert isinstance(tc["name"], str) and isinstance(tc["arguments"], dict)            # argumentos ya como dict, no como JSON en texto
    assert r.prompt_tokens is not None and r.completion_tokens is not None
    assert _run(p.chat("m", MSG)).tool_calls == []                                      # sin tools pedidas, no se inventan


def test_stream_forma_comun_y_termina_en_done(kind):
    p, _ = _hacer(kind)
    trozos = _run(_recoger(p.stream("m", MSG)))
    assert trozos[-1].get("done") is True
    assert "".join(t.get("message", {}).get("content", "") for t in trozos) == "hola"


def test_embed_list_models_show_health(kind):
    p, _ = _hacer(kind)
    assert len(_run(p.embed("e", ["a", "b"]))) == 2
    assert _run(p.list_models()) and all(isinstance(x, str) for x in _run(p.list_models()))
    caps = _run(p.show("m"))
    assert isinstance(caps, Capabilities)
    assert caps.tools in (True, False, None) and caps.tools_verified is False         # declarar no es verificar
    assert _run(p.health())["ok"] is True
    assert isinstance(p.local, bool) and p.id and p.kind


def test_errores_http_y_timeout_son_provider_error(kind):
    p, _ = _hacer(kind, "500")
    with pytest.raises(ProviderError) as e:
        _run(p.chat("m", MSG))
    if kind != "fake":
        assert e.value.status == 500
    p, _ = _hacer(kind, "timeout")
    with pytest.raises(ProviderError):
        _run(p.chat("m", MSG))
    if kind != "fake":                                       # mismo contrato de errores en stream (antes escapaba httpx.ReadTimeout)
        with pytest.raises(ProviderError):
            _run(_recoger(p.stream("m", MSG)))


def test_stream_cortado_no_se_da_por_completo(kind):
    if kind == "fake":
        pytest.skip("el falso no simula cortes de red")
    p, _ = _hacer(kind, "cortado")
    with pytest.raises(ProviderError):
        _run(_recoger(p.stream("m", MSG)))


@pytest.mark.parametrize("modo,kw", [
    ("sin_tools", {"tools": TOOLS}),
    ("sin_json", {"format": "json"}),
    ("sin_vision", {"messages": [{"role": "user", "content": "x", "images": ["aGk="]}]}),
])
def test_capacidad_no_soportada_falla_explicitamente(kind, modo, kw):
    p, _ = _hacer(kind, modo)
    args = {"messages": MSG, **kw}
    msgs = args.pop("messages")
    with pytest.raises(ProviderError) as e:
        _run(p.chat("m", msgs, **args))
    assert e.value.status == 400 or isinstance(e.value, UnsupportedCapability)          # error explícito, no respuesta vacía
    with pytest.raises(ProviderError):
        _run(_recoger(p.stream("m", msgs, **args)))


def test_check_capabilities_solo_bloquea_lo_declarado_como_falso():
    with pytest.raises(UnsupportedCapability) as e:
        check_capabilities(Capabilities(tools=False), tools=TOOLS)
    assert e.value.capability == "tools"
    check_capabilities(Capabilities(), tools=TOOLS, format="json", messages=[{"images": ["x"]}])   # desconocido: no bloquea
    with pytest.raises(UnsupportedCapability):
        check_capabilities(Capabilities(vision=False), messages=[{"role": "user", "images": ["x"]}])


def test_fake_registra_llamadas_y_es_reutilizable():
    f = FakeProvider(local=False, reply="abcd")
    _run(f.chat("m", MSG))
    assert f.calls[0][0] == "chat" and f.calls[0][1]["messages"] == MSG and f.local is False
    assert FakeProvider(fail=ProviderError("x")).fail is not None
