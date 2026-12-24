"""V2-HAR-02 (streams terminales honestos en inferencia/proveedores) y V2-INF-01 (descarga verificada). Todo con
servidores falsos (httpx.MockTransport): NO verificado contra un Ollama real."""
import asyncio
import json
from contextlib import asynccontextmanager

import httpx
import pytest

from app.inference import ollama_http as oh
from app.inference import single_model as sm
from app.inference.backend import OllamaBackend, StreamIncomplete
from app.providers.base import ProviderError
from app.providers.ollama import OllamaProvider
from app.providers.openai_compat import OpenAICompatProvider


def _nd(*items):
    return "\n".join(x if isinstance(x, str) else json.dumps(x) for x in items).encode()


def _backend_con(monkeypatch, contenido: bytes):
    cliente = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, content=contenido)))

    @asynccontextmanager
    async def sesion():
        yield cliente
    monkeypatch.setattr(oh, "session", sesion)


def _chat_stream(monkeypatch, contenido):
    _backend_con(monkeypatch, contenido)
    deltas = []
    b = OllamaBackend("http://x", "m")
    return b, deltas, b._chat_stream([{"role": "user", "content": "x"}], {"on_delta": deltas.append})


def test_har02_eof_sin_done_no_es_respuesta_completa_ni_ejecuta_tools(monkeypatch):
    tool = {"message": {"content": "", "tool_calls": [{"function": {"name": "borrar", "arguments": {"p": "a"}}}]}, "done": False}
    b, deltas, coro = _chat_stream(monkeypatch, _nd({"message": {"content": "hola"}, "done": False}, tool))
    with pytest.raises(StreamIncomplete) as e:
        asyncio.run(coro)
    assert e.value.partial == "hola" and "".join(deltas) == "hola"        # parcial visible, pero NO ModelReply con tool_calls


def test_har02_stream_con_done_devuelve_respuesta_y_usage_medido(monkeypatch):
    b, deltas, coro = _chat_stream(monkeypatch, _nd({"message": {"content": "ok"}, "done": False},
                                                    {"message": {"content": ""}, "done": True, "eval_count": 5}))
    r = asyncio.run(coro)
    assert r.content == "ok" and r.usage == {"eval_count": 5}              # solo campos presentes (medidos)


def test_har02_linea_ndjson_enorme_falla(monkeypatch):
    monkeypatch.setattr(oh, "MAX_LINE_CHARS", 50)
    b, deltas, coro = _chat_stream(monkeypatch, _nd('{"message":{"content":"' + "x" * 200 + '"},"done":false}'))
    with pytest.raises(oh.NDJSONError):
        asyncio.run(coro)


def _prov_ollama(contenido):
    return OllamaProvider("http://falso", transport=httpx.MockTransport(lambda r: httpx.Response(200, content=contenido)))


async def _todo(p):
    return [x async for x in p.stream("m", [])]


def test_har02_proveedor_ollama_eof_sin_done_error_y_error_a_mitad():
    assert len(asyncio.run(_todo(_prov_ollama(_nd({"message": {"content": "a"}, "done": True}))))) == 1
    with pytest.raises(ProviderError, match="incompleto"):
        asyncio.run(_todo(_prov_ollama(_nd({"message": {"content": "a"}, "done": False}))))
    with pytest.raises(ProviderError, match="interrumpida"):
        asyncio.run(_todo(_prov_ollama(_nd({"message": {"content": "a"}, "done": False}, {"error": "out of memory"}))))
    with pytest.raises(ProviderError, match="interrumpida"):
        asyncio.run(_todo(_prov_ollama(_nd("x", "y", "z", "w", {"done": True}))))          # demasiadas líneas rotas


def _prov_oa(texto):
    return OpenAICompatProvider("http://127.0.0.1:1", transport=httpx.MockTransport(lambda r: httpx.Response(200, content=texto.encode())))


def _sse(*cs):
    return "".join(f"data: {json.dumps({'choices': [c]})}\n\n" for c in cs)


def test_har02_proveedor_openai_terminales():
    ok = asyncio.run(_todo(_prov_oa(_sse({"delta": {"content": "a"}}) + "data: [DONE]\n\n")))
    assert ok[-1] == {"done": True}
    fin = asyncio.run(_todo(_prov_oa(_sse({"delta": {"content": "a"}}, {"delta": {}, "finish_reason": "stop"}))))
    assert fin[-1] == {"done": True}                                       # finish_reason sin [DONE]: terminal válido
    with pytest.raises(ProviderError, match="cortó"):
        asyncio.run(_todo(_prov_oa(_sse({"delta": {"content": "a"}}))))    # EOF sin terminal
    with pytest.raises(ProviderError, match="no válidos"):
        asyncio.run(_todo(_prov_oa("data: {\n\n" * 5 + "data: [DONE]\n\n")))


# ── V2-INF-01 ──────────────────────────────────────────────────────────────────────────────────
def _ensure(monkeypatch, residentes, post):
    class _C:
        async def post(self, url, json=None, timeout=None):
            return post(json)

    class _S:
        async def __aenter__(self): return _C()
        async def __aexit__(self, *a): return False

    async def fake_loaded(base):
        return {"llms": [{"nombre": n} for n in residentes], "embeddings": []}
    monkeypatch.setenv("ANDROMEDA_SINGLE_MODEL", "1")
    monkeypatch.setattr(sm, "loaded", fake_loaded)
    monkeypatch.setattr(sm, "VERIFY_WAIT_S", 0)
    monkeypatch.setattr(oh, "session", lambda: _S())
    sm._last_ok.clear(); sm.reset_failures()
    return asyncio.run(sm.ensure("http://x", "nuevo:1b", force=True))


def test_inf01_descarga_que_no_surte_efecto_no_se_da_por_hecha(monkeypatch):
    out = _ensure(monkeypatch, ["viejo:7b", "nuevo:1b"], lambda body: httpx.Response(200))     # /api/ps sigue mostrándolo
    assert out == [] and sm.failure_stats()["count"] == 1
    assert "residente" in sm.failure_stats()["last"]["error"]


def test_inf01_http_de_error_no_es_descarga(monkeypatch):
    out = _ensure(monkeypatch, ["viejo:7b"], lambda body: httpx.Response(500))
    assert out == [] and sm.failure_stats()["count"] == 1 and "HTTP 500" in sm.failure_stats()["last"]["error"]


def test_inf01_descarga_efectiva_se_informa(monkeypatch):
    res = ["viejo:7b", "nuevo:1b"]
    out = _ensure(monkeypatch, res, lambda body: (res.remove(body["model"]), httpx.Response(200))[1])
    assert out == ["viejo:7b"] and sm.failure_stats()["count"] == 0


def test_inf01_cliente_por_bucle_se_recrea_y_cierra_sin_error():
    async def uno():
        return oh.install()
    c1 = asyncio.run(uno())                      # el bucle muere con su cliente dentro
    async def dos():
        assert oh.shared() is None               # no se reutiliza el de otro bucle
        c2 = oh.install()
        assert c2 is not c1 and oh.shared() is c2
        await oh.close()
        assert oh.shared() is None
    asyncio.run(dos())
