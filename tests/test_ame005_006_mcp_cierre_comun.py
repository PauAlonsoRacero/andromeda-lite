"""AME-005/006: la rama MCP de stream_specialist cierra como la directa; un fallo tras salida/efectos no reintenta sin herramientas."""

from tests.test_ame_comun_stream_fake import fake_mcp, fake_session, lineas, run_stream

CFG = {"ollama_url": "http://127.0.0.1:1", "timeout": 5}


def test_ame005_mcp_rellena_outputs_latencias_y_no_inventa_uso(monkeypatch):
    async def swt(self, *, on_token, **kw):
        await on_token("La hora ")
        await on_token("es 14:05.")
        return "La hora es 14:05.", [{"tool": "get_current_time"}]
    mcp = fake_mcp(monkeypatch, swt)
    trozos, final = run_stream("qué hora es", {**CFG, "mcp_manager": mcp})
    md = final["metadata"]
    assert "".join(trozos) == "La hora es 14:05."
    assert md["specialists_used"] and md["latencies_by_spec"]
    assert md["errors"] is None
    assert "usage" not in md                      # desconocido, no cero


def test_ame005_stream_incompleto_marca_error_parcial(monkeypatch):
    async def swt(self, *, on_token, **kw):
        await on_token("Mitad ")
        self.stream_incompleto = True
        return "Mitad ", []
    mcp = fake_mcp(monkeypatch, swt)
    trozos, final = run_stream("qué hora es", {**CFG, "mcp_manager": mcp})
    assert final["metadata"]["specialists_used"] and final["metadata"]["errors"]


def test_ame006_fallo_tras_texto_visible_no_reintenta(monkeypatch):
    async def swt(self, *, on_token, **kw):
        await on_token("Texto ya visto. ")
        raise RuntimeError("boom")
    llamadas = []
    fake_session(monkeypatch, lineas(["REINTENTO"]), alerta=lambda: llamadas.append(1))
    mcp = fake_mcp(monkeypatch, swt)
    trozos, final = run_stream("qué hora es", {**CFG, "mcp_manager": mcp})
    assert llamadas == [] and "REINTENTO" not in "".join(trozos)
    assert "".join(trozos).strip() == "Texto ya visto."
    assert "boom" in str(final["metadata"]["errors"])


def test_ame006_fallo_tras_herramienta_sin_texto_no_reintenta(monkeypatch):
    async def swt(self, *, on_token, **kw):
        await self._run_tool_calls([{"name": "get_current_time", "input": {}}], [], "", [])
        raise RuntimeError("boom")

    async def run_tool_calls(self, *a, **k):
        return None
    import app.mcp.executor as mx
    monkeypatch.setattr(mx.MCPExecutor, "_run_tool_calls", run_tool_calls)
    llamadas = []
    fake_session(monkeypatch, lineas(["REINTENTO"]), alerta=lambda: llamadas.append(1))
    mcp = fake_mcp(monkeypatch, swt)
    trozos, final = run_stream("qué hora es", {**CFG, "mcp_manager": mcp})
    assert llamadas == [] and trozos == []
    assert final["metadata"]["error"] and "boom" in final["metadata"]["error_detail"]


def test_ame006_fallo_sin_salida_ni_efectos_si_hace_fallback(monkeypatch):
    async def swt(self, *, on_token, **kw):
        raise RuntimeError("boom")
    llamadas = []
    fake_session(monkeypatch, lineas(["Respuesta directa"]), alerta=lambda: llamadas.append(1))
    mcp = fake_mcp(monkeypatch, swt)
    trozos, final = run_stream("qué hora es", {**CFG, "mcp_manager": mcp})
    assert llamadas == [1] and "Respuesta directa" in "".join(trozos)
