"""15.2 — streaming del texto del modelo con un Ollama simulado (apagado por defecto)."""
import asyncio
import json

import httpx
import pytest

from app.agent.loop import AgentLoop, ModelReply
from app.agent.tools import ToolContext, default_registry
from app.core.workspace import Workspace
from app.inference import backend as bk
from app.inference import ollama_http as oh


def run(c):
    return asyncio.run(c)


def nd(*objs):
    return [(json.dumps(o) + "\n").encode() for o in objs]


class Serv:
    """Ollama simulado: devuelve el NDJSON troceado como se indique (un trozo puede partir una línea JSON)."""
    def __init__(self, chunks, status=200, body=None):
        self.chunks, self.status, self.body, self.requests = chunks, status, body, []

    def handler(self, req):
        self.requests.append(json.loads(req.content))
        if self.status >= 400:
            return httpx.Response(self.status, json=self.body or {"error": "x"})

        async def gen():
            for c in self.chunks:
                yield c
        return httpx.Response(200, content=gen())


@pytest.fixture
def servir(monkeypatch):
    def _s(chunks, **kw):
        s = Serv(chunks, **kw)
        monkeypatch.setattr(oh, "_new", lambda: httpx.AsyncClient(transport=httpx.MockTransport(s.handler), trust_env=False))
        return s
    return _s


def _backend():
    return bk.OllamaBackend("http://x", "m", options={"num_ctx": 4096})


def _lines():
    return nd({"message": {"role": "assistant", "content": "Ho"}, "done": False},
              {"message": {"role": "assistant", "content": "la, "}, "done": False},
              {"message": {"role": "assistant", "content": "mundo", "tool_calls": [{"function": {"name": "list_dir", "arguments": {"path": "."}}}]}, "done": False},
              {"message": {"role": "assistant", "content": ""}, "done": True, "prompt_eval_count": 7, "eval_count": 3})


def test_encendido_por_defecto_y_se_apaga_con_cero(monkeypatch, servir):
    monkeypatch.delenv("ANDROMEDA_STREAM", raising=False)
    s = servir([json.dumps({"message": {"content": "hola"}, "done": True}).encode()])
    got = []
    r = run(_backend().chat([{"role": "user", "content": "x"}], {"on_delta": got.append}))
    assert r.content == "hola" and got == ["hola"] and s.requests[0]["stream"] is True
    monkeypatch.setenv("ANDROMEDA_STREAM", "0")
    s2 = servir([json.dumps({"message": {"content": "hola"}, "done": True}).encode()])
    got2 = []
    run(_backend().chat([{"role": "user", "content": "x"}], {"on_delta": got2.append}))
    assert got2 == [] and s2.requests[0]["stream"] is False


def test_stream_agrega_igual_que_sin_stream(monkeypatch, servir):
    monkeypatch.setenv("ANDROMEDA_STREAM", "1")
    s = servir(_lines())
    got = []
    r = run(_backend().chat([{"role": "user", "content": "x"}], {"on_delta": got.append}))
    assert r.content == "Hola, mundo" and "".join(got) == "Hola, mundo"
    assert r.tool_calls == [{"name": "list_dir", "arguments": {"path": "."}}]
    assert r.usage == {"prompt_eval_count": 7, "eval_count": 3}
    assert s.requests[0]["stream"] is True


def test_un_trozo_que_parte_una_linea_json(monkeypatch, servir):
    monkeypatch.setenv("ANDROMEDA_STREAM", "1")
    raw = b"".join(_lines())
    servir([raw[:17], raw[17:60], raw[60:61], raw[61:]])           # cortes en mitad de las líneas
    r = run(_backend().chat([{"role": "user", "content": "x"}], {"on_delta": lambda t: None}))
    assert r.content == "Hola, mundo" and r.tool_calls[0]["name"] == "list_dir"


def test_structured_tambien_hace_stream(monkeypatch, servir):
    """El modo structured (JSON {message, tool_calls}) también emite en vivo; el filtro de la ronda enseña solo «message»."""
    monkeypatch.setenv("ANDROMEDA_STREAM", "1")
    s = servir([json.dumps({"message": {"content": "{}"}, "done": True}).encode()])
    run(_backend().chat([{"role": "user", "content": "x"}], {"on_delta": lambda t: None, "format": {"type": "object"}}))
    assert s.requests[0]["stream"] is True


def test_desbordamiento_de_contexto_sigue_siendo_contextoverflow(monkeypatch, servir):
    monkeypatch.setenv("ANDROMEDA_STREAM", "1")
    servir([], status=400, body={"error": "prompt exceeds the context length"})
    with pytest.raises(bk.ContextOverflow):
        run(_backend().chat([{"role": "user", "content": "x"}], {"on_delta": lambda t: None}))


def test_error_a_mitad_de_stream_es_error_real(monkeypatch, servir):
    monkeypatch.setenv("ANDROMEDA_STREAM", "1")
    servir(nd({"message": {"content": "a"}, "done": False}, {"error": "boom"}))
    with pytest.raises(oh.OllamaStreamError):
        run(_backend().chat([{"role": "user", "content": "x"}], {"on_delta": lambda t: None}))


def test_reintenta_sin_el_campo_opcional_que_rechaza(monkeypatch, servir):
    monkeypatch.setenv("ANDROMEDA_STREAM", "1")
    calls = {"n": 0}

    def h(req):
        calls["n"] += 1
        body = json.loads(req.content)
        if "truncate" in body:
            return httpx.Response(400, json={"error": "unknown field truncate"})
        return httpx.Response(200, content=b"".join(nd({"message": {"content": "ok"}, "done": True})))
    monkeypatch.setattr(oh, "_new", lambda: httpx.AsyncClient(transport=httpx.MockTransport(h), trust_env=False))
    r = run(_backend().chat([{"role": "user", "content": "x"}], {"on_delta": lambda t: None}))
    assert r.content == "ok" and calls["n"] == 2


# ── bucle: assistant_delta sin inflar events, sin <think> ────────────────────────────────────────────────
def _loop(tmp_path, chat, on_event):
    return AgentLoop(default_registry(), chat, ToolContext(Workspace(root=tmp_path, versions=False)), tool_mode="native", on_event=on_event)


def test_el_bucle_reenvia_deltas_sin_think_y_sin_inflar_events(tmp_path):
    vistos = []

    async def chat(msgs, opts):
        cb = opts["on_delta"]
        for t in ["<think>pien", "so</think>Hola", " mundo"]:
            cb(t)
        return ModelReply("<think>pienso</think>Hola mundo", [])
    lp = _loop(tmp_path, chat, vistos.append)
    r = run(lp.run([{"role": "user", "content": "x"}]))
    deltas = [e["text"] for e in vistos if e["type"] == "assistant_delta"]
    assert "".join(deltas) == "Hola mundo" and "pienso" not in "".join(deltas)
    assert not [e for e in lp.events if e["type"] == "assistant_delta"]
    assert r.text == "Hola mundo"


def test_cancelar_no_emite_mas_deltas(tmp_path):
    vistos = []

    async def chat(msgs, opts):
        opts["on_delta"]("uno")
        lp.cancel.set()
        opts["on_delta"]("dos")
        return ModelReply("unodos", [])
    lp = _loop(tmp_path, chat, vistos.append)
    run(lp.run([{"role": "user", "content": "x"}]))
    assert [e["text"] for e in vistos if e["type"] == "assistant_delta"] == ["uno"]


def test_modo_structured_enseña_solo_message_en_vivo(tmp_path):
    vistos = []

    async def chat(msgs, opts):
        assert "format" in opts and callable(opts["on_delta"])
        for t in ['{"mess', 'age": "Hola ', 'mun', 'do", "tool_', 'calls": []}']:
            opts["on_delta"](t)
        return ModelReply('{"message": "Hola mundo", "tool_calls": []}', [])
    lp = AgentLoop(default_registry(), chat, ToolContext(Workspace(root=tmp_path, versions=False)), tool_mode="structured", on_event=vistos.append)
    r = run(lp.run([{"role": "user", "content": "x"}]))
    assert "".join(e["text"] for e in vistos if e["type"] == "assistant_delta") == "Hola mundo"
    assert r.text == "Hola mundo"


def test_modo_text_no_enseña_el_bloque_de_accion(tmp_path):
    vistos = []

    async def chat(msgs, opts):
        for t in ["Creo el archivo.\n", "```andro", "meda:write path=\"a.txt\"\nhola\n```"]:
            opts["on_delta"](t)
        return ModelReply("Creo el archivo.\n```andromeda:write path=\"a.txt\"\nhola\n```", [])
    lp = AgentLoop(default_registry(), chat, ToolContext(Workspace(root=tmp_path, versions=False)), tool_mode="text", on_event=vistos.append, mode="plan")
    run(lp.run([{"role": "user", "content": "x"}]))
    visto = "".join(e["text"] for e in vistos if e["type"] == "assistant_delta")
    assert visto.startswith("Creo el archivo") and "andromeda" not in visto and "```" not in visto


def test_tool_start_solo_en_vivo(tmp_path):
    vistos, n = [], {"i": 0}

    async def chat(msgs, opts):
        n["i"] += 1
        if n["i"] == 1:
            return ModelReply("", [{"name": "list_dir", "arguments": {"path": "."}}])
        return ModelReply("listo", [])
    lp = _loop(tmp_path, chat, vistos.append)
    run(lp.run([{"role": "user", "content": "x"}]))
    ts = [e for e in vistos if e["type"] == "tool_start"]
    assert ts and ts[0]["name"] == "list_dir"
    assert not [e for e in lp.events if e["type"] == "tool_start"]
