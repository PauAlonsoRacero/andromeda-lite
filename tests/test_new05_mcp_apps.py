"""NEW-05 — interfaces de servidores MCP: adaptador aislado sobre la vista previa (servidor falso local, sin red)."""
import sys
from pathlib import Path

import pytest

from app.core.preview_csp import mcp_app_csp
from app.mcp import apps as A
from app.mcp.protocol import MCPStdioClient

FAKE = str(Path(__file__).parent / "fixtures" / "fake_mcp_tasks_server.py")


def test_csp_de_la_interfaz_sin_red_sin_mismo_origen_ni_subrecursos_propios():
    c = mcp_app_csp()
    assert c.startswith("sandbox allow-scripts;") and "allow-same-origin" not in c
    assert "connect-src 'none'" in c and "default-src 'none'" in c and "form-action 'none'" in c
    assert "'self'" not in c.replace("frame-ancestors 'self'", "")       # ni /api ni ficheros del proyecto


def test_ui_uri_solo_esquema_ui():
    class T:
        meta = {"ui": {"resourceUri": "https://malo.example/x"}}
    assert A.ui_uri(T) == ""
    T.meta = {"ui": {"resourceUri": "ui://a/b"}}
    assert A.ui_uri(T) == "ui://a/b"


def test_validacion_de_argumentos_contra_esquema():
    class T:
        input_schema = {"type": "object", "properties": {"q": {"type": "string"}, "n": {"type": "integer"}}, "required": ["q"]}
    assert A.validate_args(T, {"q": "x"}) and not A.validate_args(T, {}) and not A.validate_args(T, {"q": 1})
    assert not A.validate_args(T, {"q": "x", "n": True})


def test_rutas_http_interfaz_aislada(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app import create_app
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    with TestClient(create_app()) as cli:
        mgr = cli.app.state.mcp_manager
        c = MCPStdioClient("srv", [sys.executable, FAKE, "apps", str(tmp_path / "s.json")])
        assert cli.portal.call(c.connect)
        mgr._clients["srv"] = c
        try:
            tools = cli.get("/api/mcp/apps").json()["tools"]
            assert [t["tool"] for t in tools] == ["panel"]                 # la de https:// no cuenta como interfaz
            assert cli.post("/api/mcp/apps", json={"server_id": "srv", "tool": "ajeno"}).status_code == 404
            assert cli.post("/api/mcp/apps", json={"server_id": "srv", "tool": "rapido"}).status_code == 404
            r = cli.post("/api/mcp/apps", json={"server_id": "srv", "tool": "panel", "project_id": "p1"})
            assert r.status_code == 200, r.text
            s = r.json()["session"]
            f = cli.get(s["frame"])
            assert f.status_code == 200 and "ui/initialize" in f.text
            assert f.headers["content-security-policy"] == mcp_app_csp()
            call = f"/api/mcp/apps/{s['id']}/call"
            # otro proyecto, otro servidor, sesión falsa, argumentos fuera de esquema: fallan
            assert cli.post(call, json={"project_id": "p2", "server_id": "srv", "tool": "panel", "arguments": {"q": "a"}}).status_code == 403
            assert cli.post(call, json={"project_id": "p1", "server_id": "otro", "tool": "panel", "arguments": {"q": "a"}}).status_code == 403
            assert cli.post("/api/mcp/apps/falsa/call", json={"project_id": "p1", "server_id": "srv", "tool": "panel"}).status_code == 404
            assert cli.post(call, json={"project_id": "p1", "server_id": "srv", "tool": "panel", "arguments": {}}).json()["error_key"] == "err.mcp_app_args"
            ok = cli.post(call, json={"project_id": "p1", "server_id": "srv", "tool": "panel", "arguments": {"q": "a"}})
            if ok.status_code == 409 and ok.json().get("needs_approval"):
                pass                                                       # la política pidió aprobación: vuelve al broker
            else:
                assert ok.status_code == 200 and ok.json()["text"] == "sincrono"
            # cerrar limpia: el marco y las acciones dejan de existir
            assert cli.delete(f"/api/mcp/apps/{s['id']}").json()["closed"] is True
            assert cli.get(s["frame"]).status_code == 404
            assert cli.post(call, json={"project_id": "p1", "server_id": "srv", "tool": "panel", "arguments": {"q": "a"}}).status_code == 404
        finally:
            cli.portal.call(c.disconnect)
            mgr._clients.pop("srv", None)


@pytest.mark.parametrize("modo", ["apps"])
def test_recurso_distinto_del_pedido_se_rechaza(tmp_path, modo):
    import asyncio

    class Mgr:
        def __init__(self, c):
            self._clients = {"srv": c}

        def find_tool(self, sid, name):
            t = next(t for t in self._clients[sid].tools if t.name == "panel")
            t.meta = {"ui": {"resourceUri": "ui://panel/otro"}}          # el servidor devuelve otro uri: no se acepta
            return t

    async def go():
        c = MCPStdioClient("srv", [sys.executable, FAKE, modo, str(tmp_path / "s.json")])
        assert await c.connect()
        try:
            with pytest.raises(A.AppError) as e:
                await A.AppSessions().open(Mgr(c), "anon", "", "srv", "panel")
            assert e.value.key == "err.mcp_app_invalid"
        finally:
            await c.disconnect()
    asyncio.run(go())


def test_componente_mcpremote_aisla_el_iframe_y_limpia_al_cerrar():
    """El panel monta McpRemote; iframe sin mismo origen; al desmontar borra la sesión (el puente se prueba en node)."""
    root = Path(__file__).resolve().parents[1] / "frontend" / "src"
    src = (root / "components" / "McpRemote.jsx").read_text(encoding="utf-8")
    assert 'sandbox="allow-scripts"' in src and "allow-same-origin" not in src
    assert "onCleanup" in src and "axios.delete(`/api/mcp/apps/" in src and "checkMessage(ev, frame?.contentWindow)" in src
    assert "import McpRemote" in (root / "components" / "MCPPanel.jsx").read_text(encoding="utf-8")
