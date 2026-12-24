"""AUD-007 / AUD-008 (decisión de Pau): en Lite solo hay UN LLM activo; toda generación se serializa por endpoint,
cambiar de modelo espera a lo que está en vuelo, y los subagentes comparten el LLM activo. Todo con servidores falsos
(NO VERIFICADO contra un Ollama real)."""
import asyncio
import json

from app.inference import backend as be
from app.inference import ollama_http
from app.inference import single_model as sm


class _Resp:
    def __init__(self, status=200, body=None):
        self.status_code, self._b = status, body or {}
        self.text = ""

    def json(self):
        return self._b

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


class _Server:
    """Ollama falso: registra la concurrencia de /api/chat y los modelos residentes."""

    def __init__(self, delay=0.03):
        self.delay, self.inflight, self.max_inflight, self.order = delay, 0, 0, []
        self.resident: list[str] = []
        self.unload_status = 200

    async def post(self, url, json=None, timeout=None):
        if url.endswith("/api/generate") and json.get("keep_alive") == 0:
            if self.unload_status < 400 and json["model"] in self.resident:
                self.resident.remove(json["model"])
            return _Resp(self.unload_status)
        self.inflight += 1
        self.max_inflight = max(self.max_inflight, self.inflight)
        self.order.append(("start", json["model"]))
        if json["model"] not in self.resident:
            self.resident.append(json["model"])
        await asyncio.sleep(self.delay)
        self.inflight -= 1
        self.order.append(("end", json["model"]))
        return _Resp(200, {"message": {"content": "ok"}, "done": True})

    async def get(self, url, timeout=None):
        return _Resp(200, {"models": [{"name": n} for n in self.resident]})


def _patch(monkeypatch, server):
    class _S:
        async def __aenter__(self):
            return server

        async def __aexit__(self, *a):
            return False
    monkeypatch.setattr(ollama_http, "session", lambda: _S())
    monkeypatch.setenv("ANDROMEDA_SINGLE_MODEL", "1")
    monkeypatch.setenv("ANDROMEDA_STREAM", "0")          # el falso solo habla /api/chat sin streaming
    sm._last_ok.clear()


def test_dos_generaciones_con_modelos_distintos_no_se_solapan(monkeypatch):
    srv = _Server()
    _patch(monkeypatch, srv)

    async def go():
        a, b = be.OllamaBackend("http://x:11434", "llm-a:1b"), be.OllamaBackend("http://x:11434", "llm-b:1b")
        await asyncio.gather(a.chat([{"role": "user", "content": "1"}], {}), b.chat([{"role": "user", "content": "2"}], {}),
                             a.chat([{"role": "user", "content": "3"}], {}))
    asyncio.run(go())
    assert srv.max_inflight == 1
    assert len(srv.resident) == 1                           # al final solo queda un LLM cargado


def test_endpoints_distintos_no_se_bloquean(monkeypatch):
    srv = _Server(0.05)
    _patch(monkeypatch, srv)

    async def go():
        a, b = be.OllamaBackend("http://uno:11434", "m:1"), be.OllamaBackend("http://dos:11434", "m:1")
        await asyncio.gather(a.chat([{"role": "user", "content": "1"}], {}), b.chat([{"role": "user", "content": "2"}], {}))
    asyncio.run(go())
    assert srv.max_inflight == 2


def test_activate_espera_a_la_generacion_en_curso(monkeypatch):
    srv = _Server(0.08)
    _patch(monkeypatch, srv)

    async def go():
        a = be.OllamaBackend("http://x:11434", "llm-a:1b")
        t = asyncio.create_task(a.chat([{"role": "user", "content": "1"}], {}))
        await asyncio.sleep(0.02)
        r = await sm.activate("http://x:11434", "llm-b:1b")          # el orquestador cambia de LLM activo
        await t
        return r
    r = asyncio.run(go())
    assert srv.order[:2] == [("start", "llm-a:1b"), ("end", "llm-a:1b")]
    assert sm.get_active() == "llm-b:1b" and r["activo"] == "llm-b:1b"
    assert "llm-a:1b" in r["descargados"]


def test_ensure_no_descarga_lo_que_esta_generando(monkeypatch):
    srv = _Server(0.08)
    _patch(monkeypatch, srv)

    async def go():
        a = be.OllamaBackend("http://x:11434", "llm-a:1b")
        t = asyncio.create_task(a.chat([{"role": "user", "content": "1"}], {}))
        await asyncio.sleep(0.02)
        await sm.ensure("http://x:11434", "llm-b:1b", force=True)    # ruta de chat B: no puede descargar A a mitad de generación
        assert srv.inflight == 0
        await t
    asyncio.run(go())


def test_volver_al_modelo_anterior_dentro_de_la_ventana_recarga(monkeypatch):
    srv = _Server()
    _patch(monkeypatch, srv)

    async def go():
        await sm.ensure("http://x:11434", "llm-a:1b")
        srv.resident[:] = ["llm-a:1b"]
        await sm.ensure("http://x:11434", "llm-b:1b")
        srv.resident[:] = ["llm-b:1b"]
        return await sm.ensure("http://x:11434", "llm-a:1b")         # <15 s: la caché NO debe saltarse la descarga de B
    assert asyncio.run(go()) == ["llm-b:1b"]


def test_http500_al_descargar_no_cuenta_como_descargado(monkeypatch):
    srv = _Server()
    srv.resident[:] = ["llm-a:1b"]
    srv.unload_status = 500
    _patch(monkeypatch, srv)
    sm.reset_failures()
    out = asyncio.run(sm.ensure("http://x:11434", "llm-b:1b", force=True))
    assert out == [] and sm.failure_stats()["count"] >= 1


def test_subagentes_comparten_el_llm_activo_y_se_serializan(monkeypatch, tmp_path):
    """Tres subagentes en paralelo pasan por el mismo backend: una sola petición en vuelo, un solo modelo."""
    from app.agent import subagents as sa
    from app.agent.loop import ModelReply
    from app.agent.registry import build_registry
    from app.agent.tools import ToolContext
    from app.core.workspace import Workspace
    srv = _Server(0.04)
    _patch(monkeypatch, srv)
    backend = be.OllamaBackend("http://x:11434", "llm-a:1b")

    async def chat(messages, opts):
        await backend.chat(messages, opts)
        return ModelReply(json.dumps({"summary": "ok", "citations": []}))

    async def go():
        ctx = ToolContext(Workspace(tmp_path), extra={})
        return await asyncio.gather(*[sa.run_subagent("lector", "t", {}, registry=build_registry(), chat=chat, ctx=ctx) for _ in range(3)])
    rs = asyncio.run(go())
    assert all(r["summary"] == "ok" for r in rs)
    assert srv.max_inflight == 1 and {m for _, m in srv.order} == {"llm-a:1b"}


def test_backend_protocol_ampliado_sin_romper_proveedores_viejos():
    """AUD-008: `stream_chat`/`health` son capacidades OPCIONALES declaradas; un proveedor viejo sigue siendo válido."""
    assert isinstance(be.OllamaBackend("http://x", "m"), be.InferenceBackend)
    caps = be.backend_capabilities(be.OllamaBackend("http://x", "m"))
    assert {"chat", "embed", "list_models", "capabilities", "context_info"} <= caps["required"]
    assert {"stream_chat", "health"} <= caps["optional"] and {"stream_chat", "health"} <= caps["provides"]

    class Fake:
        name = "fake"

        async def chat(self, m, o): ...
        async def embed(self, t, m): ...
        async def list_models(self): ...
        async def capabilities(self, m): ...
        async def context_info(self, m): ...
    assert isinstance(Fake(), be.InferenceBackend)
    assert be.backend_capabilities(Fake())["provides"] == set()


def test_health_y_stream_chat_de_ollama(monkeypatch):
    srv = _Server()
    _patch(monkeypatch, srv)
    b = be.OllamaBackend("http://x:11434", "llm-a:1b")
    h = asyncio.run(b.health())
    assert h["ok"] is True and h["backend"] == "ollama"
    got = []
    r = asyncio.run(b.stream_chat([{"role": "user", "content": "x"}], {}, got.append))
    assert r.content == "ok"
