"""P21 · capa de proveedores con servidores HTTP falsos (httpx.MockTransport): Ollama y compatible con OpenAI."""
import asyncio
import json

import httpx
import pytest

from app.providers import Capabilities, ProviderError
from app.providers.ollama import OllamaProvider
from app.providers.openai_compat import OpenAICompatProvider
from app.providers.registry import ProviderRegistry


def _ollama_falso(vistos):
    def h(req: httpx.Request):
        body = json.loads(req.content or b"{}")
        vistos.append((req.url.path, body))
        if req.url.path == "/api/chat" and body.get("stream"):
            lineas = [{"message": {"content": "ho"}, "done": False}, {"message": {"content": "la"}, "done": True}]
            return httpx.Response(200, content="\n".join(json.dumps(x) for x in lineas).encode())
        if req.url.path == "/api/chat":
            if body["model"] == "no-existe":
                return httpx.Response(404, json={"error": "model 'no-existe' not found"})
            return httpx.Response(200, json={"message": {"content": "hola", "tool_calls": [
                {"function": {"name": "leer", "arguments": {"p": "a"}}}] if body.get("tools") else []},
                "prompt_eval_count": 12, "eval_count": 3, "prompt_eval_duration": 5_000_000})
        if req.url.path == "/api/show":
            return httpx.Response(200, json={"capabilities": ["completion", "tools"], "model_info": {"qwen3.context_length": 40960},
                                             "details": {"parameter_size": "8.2B", "quantization_level": "Q4_K_M"}})
        if req.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "qwen3:8b"}]})
        if req.url.path == "/api/embed":
            return httpx.Response(200, json={"embeddings": [[0.1, 0.2]] * len(body["input"])})
        if req.url.path == "/api/version":
            return httpx.Response(200, json={"version": "0.13.3"})
        return httpx.Response(404)
    return httpx.MockTransport(h)


def test_ollama_chat_tools_num_ctx_y_metricas(monkeypatch):
    from app.core import inference_tuning as it
    from types import SimpleNamespace
    monkeypatch.setattr(it, "_CURRENT_HARDWARE", SimpleNamespace(total_vram_gb=44.0, ram_total_gb=48.0, cpu_cores=16, acceleration="metal"))
    vistos = []
    p = OllamaProvider("http://falso", transport=_ollama_falso(vistos))
    r = asyncio.run(p.chat("modelo-x:1b", [{"role": "user", "content": "hola"}], tools=[{"type": "function"}], think=True,
                           format={"type": "object"}))
    assert r.content == "hola" and r.tool_calls and r.prompt_tokens == 12 and r.prompt_ms == 5.0
    body = vistos[-1][1]
    assert body["options"].get("num_ctx") and body["keep_alive"]
    assert "think" not in body and "format" in body                       # nunca los dos juntos (HN4)


def test_ollama_stream_show_tags_embed_health():
    p = OllamaProvider("http://falso", transport=_ollama_falso([]))

    async def flujo():
        trozos = [x async for x in p.stream("m", [{"role": "user", "content": "x"}])]
        return trozos, await p.show("qwen3:8b"), await p.list_models(), await p.embed("e", ["a", "b"]), await p.health()
    trozos, caps, modelos, emb, salud = asyncio.run(flujo())
    assert "".join(t["message"]["content"] for t in trozos) == "hola"
    assert caps.tools is True and caps.vision is False and caps.ctx_max == 40960 and caps.params_b == 8.2
    assert caps.tools_verified is False                                     # declarar no es verificar (P22)
    assert modelos == ["qwen3:8b"] and len(emb) == 2 and salud["ok"]


def test_ollama_errores_claros_y_timeout():
    p = OllamaProvider("http://falso", transport=_ollama_falso([]))
    with pytest.raises(ProviderError) as e:
        asyncio.run(p.chat("no-existe", [{"role": "user", "content": "x"}]))
    assert e.value.status == 404

    def lento(req):
        raise httpx.ReadTimeout("lento")
    q = OllamaProvider("http://falso", transport=httpx.MockTransport(lento))
    with pytest.raises(ProviderError):
        asyncio.run(q.chat("m", []))


def test_ollama_reintenta_solo_errores_de_conexion(monkeypatch):
    n = []

    def caido(req):
        n.append(1)
        raise httpx.ConnectError("no")
    monkeypatch.setattr(asyncio, "sleep", lambda *_: asyncio.ensure_future(asyncio.sleep(0)) if False else _nada())
    p = OllamaProvider("http://falso", transport=httpx.MockTransport(caido))
    with pytest.raises(ProviderError):
        asyncio.run(p.chat("m", []))
    assert len(n) == 3


async def _nada():
    return None


def _openai_falso(vistos):
    def h(req):
        vistos.append((req.url.path, dict(req.headers), json.loads(req.content or b"{}")))
        if req.url.path == "/v1/chat/completions":
            body = json.loads(req.content)
            if body.get("stream"):
                txt = "".join(f"data: {json.dumps({'choices': [{'delta': {'content': c}}]})}\n\n" for c in ("ho", "la"))
                return httpx.Response(200, content=(txt + "data: [DONE]\n\n").encode())
            return httpx.Response(200, json={"choices": [{"message": {"content": "ok", "tool_calls": [
                {"function": {"name": "leer", "arguments": "{\"p\": 1}"}}]}}], "usage": {"prompt_tokens": 7}})
        if req.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "local-7b"}]})
        if req.url.path == "/v1/embeddings":
            return httpx.Response(200, json={"data": [{"embedding": [1.0]}]})
        return httpx.Response(500, text="fallo")
    return httpx.MockTransport(h)


def test_openai_compat_chat_stream_tools_modelos(monkeypatch):
    from app.mcp import secrets_store
    monkeypatch.setattr(secrets_store, "get", lambda k: "sk-secreta" if k == "LMS_KEY" else None)
    vistos = []
    p = OpenAICompatProvider("http://127.0.0.1:1234", api_key_name="LMS_KEY", transport=_openai_falso(vistos))

    async def flujo():
        r = await p.chat("local-7b", [{"role": "user", "content": "x"}], tools=[{"type": "function"}], format={"type": "object"},
                         options={"temperature": 0, "num_predict": 50})
        s = [x async for x in p.stream("local-7b", [])]
        return r, s, await p.list_models(), await p.embed("e", ["a"]), await p.show("local-7b")
    r, s, modelos, emb, caps = asyncio.run(flujo())
    assert r.content == "ok" and r.tool_calls[0]["function"]["arguments"] == {"p": 1} and r.prompt_tokens == 7
    assert "".join(x.get("message", {}).get("content", "") for x in s) == "hola"
    assert modelos == ["local-7b"] and emb == [[1.0]] and caps == Capabilities(source="desconocido")
    cab, cuerpo = vistos[0][1], vistos[0][2]
    assert cab["authorization"] == "Bearer sk-secreta" and cuerpo["max_tokens"] == 50
    assert cuerpo["response_format"]["type"] == "json_schema" and p.local is True


def test_registro_local_por_defecto_y_remoto_solo_confirmado():
    r = ProviderRegistry([{"id": "lms", "type": "openai_compat", "base_url": "http://127.0.0.1:1234", "models": ["local-7b"]},
                          {"id": "nube", "type": "openai_compat", "base_url": "https://api.ejemplo.com"},
                          {"id": "nube2", "type": "openai_compat", "base_url": "https://api.ejemplo.com", "confirmed_remote": True}],
                         default_url="http://127.0.0.1:11434")
    assert r.ids() == ["ollama", "lms", "nube2"] and any("nube:" in x for x in r.rejected)
    assert r.for_model("local-7b")[0].id == "lms" and r.for_model("qwen3:8b")[0].id == "ollama"
    assert r.for_model("nube2/gpt-x") == (r.get("nube2"), "gpt-x")


def test_executor_mcp_usa_el_proveedor():
    import inspect

    from app.mcp import executor
    assert "provider_for(" in inspect.getsource(executor.MCPExecutor._call_model)
