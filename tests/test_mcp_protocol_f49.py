"""F49 — contratos del cliente MCP con servidores de dos generaciones (2024-11-05 y 2026-07-28 sin estado).
La versión 2026-07-28 se implementó a partir de la descripción del prompt, no de la especificación publicada."""
import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))
from app.mcp.protocol import MCPStdioClient, MCPTool, sort_tools  # noqa: E402

FAKE = str(Path(__file__).parent / "fixtures" / "fake_mcp_server.py")


def _run(modo, coro):
    async def go():
        c = MCPStdioClient("fake", [sys.executable, FAKE, modo])
        try:
            ok = await c.connect()
            return await coro(c, ok)
        finally:
            await c.disconnect()
    return asyncio.run(go())


def test_servidor_antiguo_2024_funciona_y_ordena():
    async def f(c, ok):
        assert ok and c.protocol_version == "2024-11-05"
        assert [t.name for t in c.tools] == ["alfa", "beta", "zeta"]          # paginado y ordenado
        r = await c.call_tool("alfa", {})
        assert not r.is_error and r.text == "ok"                              # sin resultType = complete
    _run("legacy", f)


def test_servidor_2025_negocia_su_version():
    async def f(c, ok):
        assert ok and c.protocol_version == "2025-11-25"
    _run("v2025", f)


def test_servidor_sin_estado_manda_meta_y_resulttype():
    async def f(c, ok):
        assert ok and c.protocol_version == "2026-07-28"
        r = await c.call_tool("meta", {})
        meta = json.loads(r.text)
        assert meta["io.modelcontextprotocol/protocolVersion"] == "2026-07-28"          # claves con espacio de nombres (changelog oficial)
        assert meta["io.modelcontextprotocol/clientInfo"]["name"] == "andromeda" and "io.modelcontextprotocol/clientCapabilities" in meta
    _run("stateless", f)


def test_antiguo_no_recibe_meta():
    async def f(c, ok):
        r = await c.call_tool("meta", {})
        assert json.loads(r.text) is None
    _run("legacy", f)


def test_input_required_se_explica_no_se_finge():
    async def f(c, ok):
        r = await c.call_tool("alfa", {})
        assert r.is_error and "input_required" in r.error_msg
    _run("input", f)


def test_version_desconocida_se_rechaza_con_motivo():
    async def f(c, ok):
        assert ok is False and "2099-01-01" in c.last_error and not c.connected
    _run("futuro", f)


def test_ttl_caduca_y_refresca():
    async def f(c, ok):
        assert ok and not await c.refresh_tools()                              # recién cargado: vigente
        await asyncio.sleep(0.12)
        assert c.tools_stale() and await c.refresh_tools()
        assert [t.name for t in c.tools] == ["alfa", "beta", "zeta"]
    _run("stateless", f)


def test_servidor_sin_ttl_no_caduca():
    async def f(c, ok):
        assert not c.tools_stale()
    _run("legacy", f)


def test_discover_no_retrasa_el_arranque_con_servidor_antiguo():
    t0 = time.perf_counter()
    _run("legacy", lambda c, ok: asyncio.sleep(0))
    assert time.perf_counter() - t0 < 5


def test_sort_tools_estable_entre_servidores():
    mk = lambda s, n: MCPTool(name=n, description="", input_schema={}, server_id=s)  # noqa: E731
    a = sort_tools([mk("b", "x"), mk("a", "z"), mk("a", "c")])
    assert [(t.server_id, t.name) for t in a] == [("a", "c"), ("a", "z"), ("b", "x")]


def test_discover_lleva_meta_y_serverinfo_sale_de_meta():
    """18.4: `server/discover` lleva `_meta` y la identidad del servidor viene en `_meta[...serverInfo]`."""
    async def f(c, ok):
        assert ok and c.server_info.get("name") == "fake"
    _run("stateless", f)


def test_error_moderno_de_version_no_cae_a_initialize():
    """18.4: UnsupportedProtocolVersionError sin versión común → rechazo claro, sin degradar a `initialize`."""
    async def f(c, ok):
        assert not ok
        assert "2099-01-01" in c.last_error
    _run("moderno_viejo", f)


def test_proceso_muerto_se_nota_en_connected():
    async def f(c, ok):
        assert ok and c.connected
        c._process.kill()
        await c._process.wait()
        assert c.connected is False and "inesperadamente" in c.last_error
    _run("stateless", f)


def test_servidor_sin_estado_lento_no_se_da_por_roto():
    """13-dic (informe de diagnóstico, pandoc): el primer server/discover caduca porque el servidor tarda en arrancar,
    `initialize` responde -32022 «connection is serving the 2026-07-28 protocol». Antes: servidor sin conectar."""
    async def f(c, ok):
        assert ok, c.last_error
        assert c.protocol_version == "2026-07-28"
        assert [t.name for t in c.tools] == ["alfa", "beta", "zeta"]
    _run("lento", f)
