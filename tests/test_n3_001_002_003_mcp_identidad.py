"""N3-001/002/003 — un fallo de huellas no abre el catálogo; /api/mcp/call no ejecuta con `ask`; la autorización se
decide sobre la identidad RESUELTA (servidor + herramienta real), no sobre el nombre.
"""
import asyncio

import pytest
from fastapi.testclient import TestClient

from app.core import permissions as perm
from app.core.policy_decl import DeclPolicy
from app.mcp.fingerprint import FingerprintError, FingerprintStore
from app.mcp.protocol import MCPResult, MCPTool


def T(name, desc="d", server="srv", ann=None):
    return MCPTool(name=name, description=desc, input_schema={"type": "object", "properties": {}}, server_id=server,
                   annotations=ann or {})


# ── N3-001 ──────────────────────────────────────────────────────────────────
def test_huellas_corruptas_no_hacen_tofu_ni_se_sobrescriben(tmp_path):
    st = FingerprintStore(tmp_path)
    (tmp_path / "mcp_fingerprints.json").write_text("{no es json", encoding="utf-8")
    with pytest.raises(FingerprintError):
        st.check("global/x", [T("a")])
    assert (tmp_path / "mcp_fingerprints.json").read_text(encoding="utf-8") == "{no es json"


def test_huellas_con_forma_invalida_tambien_fallan_cerrado(tmp_path):
    st = FingerprintStore(tmp_path)
    (tmp_path / "mcp_fingerprints.json").write_text("[1,2]", encoding="utf-8")
    with pytest.raises(FingerprintError):
        st.check("global/x", [T("a")])


def _manager(tmp_path, monkeypatch, tools):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    import app.mcp.manager as mm
    llamadas = []

    class C:
        connected, last_error = True, ""

        def __init__(self, server_id="", command=None, env=None):
            self.server_id = server_id
            self.tools = [MCPTool(t.name, t.description, t.input_schema, server_id, t.annotations) for t in tools]

        async def connect(self):
            return True

        async def call_tool(self, name, args):
            llamadas.append((name, args))
            return MCPResult(tool_name=name, server_id=self.server_id, content=[{"type": "text", "text": "hecho"}])

    monkeypatch.setattr(mm, "MCPStdioClient", C)
    m = mm.MCPManager()
    asyncio.run(m._connect_server("srv", {"command": ["x"]}))
    m._rebuild_tools()
    return m, llamadas


def test_excepcion_al_comprobar_huellas_retira_todas_las_herramientas_y_no_ejecuta(tmp_path, monkeypatch):
    (tmp_path).mkdir(exist_ok=True)
    (tmp_path / "mcp_fingerprints.json").write_text("{corrupto", encoding="utf-8")
    m, llamadas = _manager(tmp_path, monkeypatch, [T("a"), T("b")])
    assert [t.name for t in m.tools if t.server_id == "srv"] == []
    assert {n: i["kind"] for n, i in m.blocked["srv"].items()} == {"a": "verification_failed", "b": "verification_failed"}
    r = asyncio.run(m.call_tool("a", {}, "srv"))                         # por par explícito
    assert r.is_error and llamadas == []
    r = asyncio.run(m.call_tool("srv__a", {}))                          # por alias expuesto
    assert r.is_error and llamadas == []


def test_verification_failed_no_se_puede_reaprobar_desde_la_api(tmp_path, monkeypatch):
    (tmp_path / "mcp_fingerprints.json").write_text("{corrupto", encoding="utf-8")
    m, _ = _manager(tmp_path, monkeypatch, [T("a")])
    from app import create_app
    with TestClient(create_app()) as c:
        c.app.state.mcp_manager = m
        assert c.post("/api/mcp/changes/approve", json={"server": "srv", "tool": "a"}).status_code == 404
    assert "a" in m.blocked["srv"]


def test_excepcion_inesperada_en_check_tambien_bloquea(tmp_path, monkeypatch):
    monkeypatch.setattr(FingerprintStore, "check", lambda self, scope, tools: (_ for _ in ()).throw(RuntimeError("x")))
    m, llamadas = _manager(tmp_path, monkeypatch, [T("a")])
    assert m.blocked["srv"]["a"]["kind"] == "verification_failed"
    assert asyncio.run(m.call_tool("a", {}, "srv")).is_error and llamadas == []


# ── N3-002 / N3-003 ─────────────────────────────────────────────────────────
class Espia:
    """Gestor falso: registra cada llamada que llegaría a un servidor."""

    def __init__(self, tools, names=None):
        self.tools = tools
        self._clients = {t.server_id: type("C", (), {"tools": [x for x in tools if x.server_id == t.server_id]})() for t in tools}
        self._names = names or {}
        self.calls = []

    def resolve(self, name, server_id=None):
        if server_id is not None:
            return server_id, name
        return self._names.get(name, (None, name))

    def find_tool(self, sid, real):
        return next((t for t in self.tools if t.server_id == sid and t.name == real), None)

    def _load_config(self):
        return {"servers": {}}

    async def call_tool(self, name, args, server_id=None, timeout_s=None):
        self.calls.append((server_id, name, args))
        return MCPResult(tool_name=name, server_id=server_id or "", content=[{"type": "text", "text": "ok"}])


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    from app import create_app
    with TestClient(create_app()) as c:
        yield c


def _policy(monkeypatch, **kw):
    pol = perm.Policy(**kw)
    monkeypatch.setattr(perm, "current_policy", lambda project_root=None: pol)
    return pol


def test_ask_declarativo_no_ejecuta_y_devuelve_409_con_digest(api, monkeypatch):
    _policy(monkeypatch, decl=DeclPolicy({}, "ask", "t"))
    esp = Espia([T("hacer_algo", server="ext")])
    api.app.state.mcp_manager = esp
    r = api.post("/api/mcp/call", json={"tool": "hacer_algo", "arguments": {"x": 1}, "server_id": "ext"})
    assert r.status_code == 409 and r.json().get("digest")
    assert esp.calls == []
    # aprobación exacta: el mismo digest, una sola vez
    assert perm.APPROVALS.approve(r.json()["digest"]) is not None
    r2 = api.post("/api/mcp/call", json={"tool": "hacer_algo", "arguments": {"x": 1}, "server_id": "ext"})
    assert r2.status_code == 200 and len(esp.calls) == 1
    r3 = api.post("/api/mcp/call", json={"tool": "hacer_algo", "arguments": {"x": 1}, "server_id": "ext"})
    assert r3.status_code == 409 and len(esp.calls) == 1                  # un solo uso


def test_aprobar_unos_argumentos_no_ejecuta_otros(api, monkeypatch):
    _policy(monkeypatch, decl=DeclPolicy({}, "ask", "t"))
    esp = Espia([T("hacer_algo", server="ext")])
    api.app.state.mcp_manager = esp
    a = api.post("/api/mcp/call", json={"tool": "hacer_algo", "arguments": {"x": 1}, "server_id": "ext"}).json()
    perm.APPROVALS.approve(a["digest"])
    r = api.post("/api/mcp/call", json={"tool": "hacer_algo", "arguments": {"x": 2}, "server_id": "ext"})
    assert r.status_code == 409 and esp.calls == []


def test_deny_sigue_sin_ejecutar(api, monkeypatch):
    _policy(monkeypatch, deny=("hacer_algo",))
    esp = Espia([T("hacer_algo", server="ext")])
    api.app.state.mcp_manager = esp
    assert api.post("/api/mcp/call", json={"tool": "hacer_algo", "arguments": {}, "server_id": "ext"}).status_code == 403
    assert esp.calls == []


def test_homonimo_read_file_externo_no_es_lectura_en_modo_solo_lectura(api, monkeypatch):
    _policy(monkeypatch, sandbox=perm.Sandbox.READ_ONLY)
    esp = Espia([T("read_file", server="ext")])                           # sin readOnlyHint ni confianza
    api.app.state.mcp_manager = esp
    r = api.post("/api/mcp/call", json={"tool": "read_file", "arguments": {}, "server_id": "ext"})
    assert r.status_code == 403 and esp.calls == []


def test_destino_inexistente_no_se_ejecuta(api, monkeypatch):
    _policy(monkeypatch)
    esp = Espia([T("a", server="ext")])
    api.app.state.mcp_manager = esp
    r = api.post("/api/mcp/call", json={"tool": "no_existe", "arguments": {}})
    assert r.status_code == 404 and esp.calls == []


def test_se_ejecuta_la_identidad_autorizada_con_servidor_explicito(api, monkeypatch):
    _policy(monkeypatch)
    esp = Espia([T("x", server="ext")], names={"ext__x": ("ext", "x")})
    api.app.state.mcp_manager = esp
    r = api.post("/api/mcp/call", json={"tool": "ext__x", "arguments": {}})
    assert r.status_code == 200 and esp.calls == [("ext", "x", {})]


def test_argumentos_no_objeto_se_rechazan(api, monkeypatch):
    _policy(monkeypatch)
    esp = Espia([T("x", server="ext")])
    api.app.state.mcp_manager = esp
    assert api.post("/api/mcp/call", json={"tool": "x", "arguments": [1], "server_id": "ext"}).status_code == 400
    assert esp.calls == []


# ── N41-002 (backend): ask no abre el navegador ──────────────────────────────
def test_open_url_con_ask_no_abre_y_devuelve_409(api, monkeypatch):
    _policy(monkeypatch, decl=DeclPolicy({}, "ask", "t"))
    abiertos = []
    import app.routes.system_open as so
    monkeypatch.setattr(so.webbrowser, "open", lambda *a, **k: abiertos.append(a) or True)
    r = api.post("/api/system/open-url", json={"url": "https://example.com/"})
    assert r.status_code == 409 and r.json()["digest"] and abiertos == []
    perm.APPROVALS.approve(r.json()["digest"])
    assert api.post("/api/system/open-url", json={"url": "https://example.com/"}).json() == {"opened": True}
    assert len(abiertos) == 1


def test_open_url_allow_sigue_abriendo(api, monkeypatch):
    _policy(monkeypatch)
    import app.routes.system_open as so
    monkeypatch.setattr(so.webbrowser, "open", lambda *a, **k: True)
    assert api.post("/api/system/open-url", json={"url": "https://example.com/"}).json() == {"opened": True}
