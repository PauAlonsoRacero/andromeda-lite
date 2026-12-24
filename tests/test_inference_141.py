"""Fase 0.3 — contrato de inferencia: /api/chat con num_ctx, sin /v1, 400 por contexto → compactar y reintentar UNA vez."""
import asyncio
import re
from pathlib import Path

import httpx
import pytest

from app.agent.loop import AgentLoop, ModelReply
from app.agent.tools import ToolContext, default_registry
from app.context.meter import ContextMeter
from app.core.workspace import Workspace
from app.inference.backend import ContextOverflow, InferenceBackend, OllamaBackend

ROOT = Path(__file__).resolve().parent.parent


def run(c):
    return asyncio.run(c)


class FakeClient:
    """Sustituye a httpx.AsyncClient: guarda las peticiones y contesta con lo que diga `respuestas`."""
    peticiones: list = []
    respuestas: list = []

    def __init__(self, *a, **k): ...
    async def __aenter__(self): return self
    async def __aexit__(self, *a): return False

    async def post(self, url, json=None, **k):  # noqa: F811
        FakeClient.peticiones.append((url, json))
        status, body = FakeClient.respuestas.pop(0)
        return httpx.Response(status, json=body, request=httpx.Request("POST", url))

    async def get(self, url, **k):
        FakeClient.peticiones.append((url, None))
        status, body = FakeClient.respuestas.pop(0)
        return httpx.Response(status, json=body, request=httpx.Request("GET", url))


@pytest.fixture
def fake(monkeypatch):
    from app.providers.load_profile import PROFILES
    PROFILES.reset()                                                   # el perfil de «m» que dejara otra prueba subiría num_ctx
    FakeClient.peticiones, FakeClient.respuestas = [], []
    monkeypatch.setattr("app.inference.backend.httpx.AsyncClient", FakeClient)
    return FakeClient


OK = (200, {"message": {"content": "hola"}, "prompt_eval_count": 10, "eval_count": 2})


def test_el_modelo_recibe_num_ctx_y_se_usa_api_chat(fake):
    fake.respuestas = [OK]
    b = OllamaBackend("http://x:11434/", "m", options={"num_ctx": 8192, "temperature": 0})
    r = run(b.chat([{"role": "user", "content": "hi"}], {}))
    url, body = fake.peticiones[0]
    assert url == "http://x:11434/api/chat" and body["options"]["num_ctx"] == 8192
    assert body["truncate"] is False and body["shift"] is False
    assert r.content == "hola" and r.usage["prompt_eval_count"] == 10


def test_se_puede_apagar_el_modo_estricto(fake, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_STRICT_CONTEXT", "0")
    fake.respuestas = [OK]
    run(OllamaBackend("http://x", "m").chat([], {}))
    assert "truncate" not in fake.peticiones[0][1] and "shift" not in fake.peticiones[0][1]


def test_400_por_contexto_es_contextoverflow_y_otro_400_no(fake):
    fake.respuestas = [(400, {"error": "prompt exceeds the context length (num_ctx=4096)"})]
    with pytest.raises(ContextOverflow):
        run(OllamaBackend("http://x", "m").chat([], {}))
    fake.respuestas = [(400, {"error": "invalid tool schema"})]
    with pytest.raises(httpx.HTTPStatusError):
        run(OllamaBackend("http://x", "m").chat([], {}))


def test_backend_cumple_la_interfaz_y_lista_modelos_y_contexto(fake):
    b = OllamaBackend("http://x", "m", options={"num_ctx": 4096})
    assert isinstance(b, InferenceBackend)
    fake.respuestas = [(200, {"models": [{"name": "a:1"}, {"name": "b:2"}]})]
    assert run(b.list_models()) == ["a:1", "b:2"]
    fake.respuestas = [(200, {"capabilities": ["completion", "tools"], "model_info": {"llama.context_length": 131072}})]
    assert run(b.context_info("m")) == {"max_context": 131072, "num_ctx_request": 4096}
    fake.respuestas = [(200, {"embeddings": [[0.1, 0.2]]})]
    assert run(b.embed(["t"], "e")) == [[0.1, 0.2]]


def _loop(chat, tmp_path, **kw):
    ctx = ToolContext(Workspace(root=tmp_path, versions=False))
    return AgentLoop(default_registry(), chat, ctx, tool_mode="text", mode="chat", num_ctx=2048, meter=ContextMeter(tmp_path / "m.db"), **kw)


def test_overflow_compacta_y_reintenta_una_sola_vez(tmp_path):
    llamadas = []

    async def chat(msgs, opts):
        if "Actualiza el resumen" in str(msgs[-1].get("content")):      # llamada del resumidor: responde normal
            return ModelReply(content="resumen breve")
        llamadas.append(len(msgs))
        if len(llamadas) == 1:
            raise ContextOverflow("too long")
        return ModelReply(content="listo")

    loop = _loop(chat, tmp_path)
    historial = [{"role": "user" if i % 2 == 0 else "assistant", "content": f"mensaje {i} " + "x" * 40} for i in range(30)]
    res = run(loop.run(historial))
    assert res.text == "listo" and len(llamadas) == 2
    assert any(e["type"] == "context_overflow" for e in loop.events)
    assert llamadas[1] < llamadas[0]                         # el segundo intento llevó menos mensajes (compactado)


def test_segundo_overflow_sube_el_error_sin_bucle(tmp_path):
    n = []

    async def chat(msgs, opts):
        if "Actualiza el resumen" in str(msgs[-1].get("content")):
            return ModelReply(content="resumen breve")
        n.append(1)
        raise ContextOverflow("too long")

    loop = _loop(chat, tmp_path)
    with pytest.raises(ContextOverflow):
        run(loop.run([{"role": "user", "content": "hola"}] * 12))
    assert len(n) == 2                                         # una llamada + UN reintento, nunca más


def test_ninguna_ruta_usa_la_api_v1_de_ollama():
    malas = []
    for p in (ROOT / "backend/app").rglob("*.py"):
        t = p.read_text(encoding="utf-8")
        if p.name == "openai_compat.py" and p.parent.name == "providers":
            continue                     # P21: para servidores compatibles con OpenAI (LM Studio, vLLM…), no para Ollama
        if p.name == "backend_iface.py" and p.parent.name == "providers":
            continue                     # AD4 BE-01: adaptador OpenAI-compat para llama-server/LM Studio/vLLM; el de Ollama usa la API nativa
        if re.search(r"""["'/]v1/(chat/completions|completions|embeddings|models)""", t):
            malas.append(str(p.relative_to(ROOT)))
    assert malas == [], f"/v1 ignora num_ctx: {malas}"


def test_precompacta_antes_de_enviar_si_el_prompt_roza_la_ventana(tmp_path):
    """Diagnóstico real (lfm2.5:24b, 16 k): el servidor rechazó 16 411 y 19 540 tokens. Ahora se compacta ANTES de enviar y no hay rechazo."""
    llamadas = []

    async def chat(msgs, opts):
        if "Actualiza el resumen" in str(msgs[-1].get("content")):
            return ModelReply(content="resumen breve")
        llamadas.append(sum(len(str(m.get("content", ""))) for m in msgs))
        return ModelReply(content="listo")

    loop = _loop(chat, tmp_path)
    historial = [{"role": "system", "content": "sistema"}]
    for i in range(12):
        historial += [{"role": "user", "content": f"pregunta {i} " + "x" * 600},
                      {"role": "tool", "content": "r" * 900, "tool_call_id": str(i), "name": "read_file"}]
    eventos = []
    loop._emit = lambda **kw: eventos.append(kw)
    nofit = loop._fit
    loop._fit = lambda m, sc: m if len(m) == len(historial) else nofit(m, sc)   # _fit no recorta (como en el diagnóstico real): la red de seguridad debe hacerlo
    antes = sum(len(str(m.get("content", ""))) for m in historial)
    r = run(loop._ask(historial))
    assert r.content == "listo" and not any(e.get("type") == "context_overflow" for e in eventos)
    assert any("se compacta antes de enviar" in str(e.get("text", "")) for e in eventos), eventos[:3]
    assert llamadas and llamadas[-1] < antes
    assert sum(len(str(m.get("content", ""))) for m in historial) < antes      # E14: la limpieza se queda en el historial del bucle
