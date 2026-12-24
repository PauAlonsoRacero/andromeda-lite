"""N42-001 / V2-SEC-01 — una aprobación vale para UNA operación en UN contexto y bajo UNA política.

Aprobar A nunca ejecuta B: el digest incluye contexto (proyecto/workspace/conversación/servidor) y la firma de la política;
el payload tipado no se sobrescribe; al aprobar se revalida contra la política vigente (deny sigue ganando).
"""
import pytest
from fastapi.testclient import TestClient

from app.core import permissions as perm
from app.core.permissions import ApprovalStore, ToolCall
from app.core.policy_decl import DeclPolicy


def _ask(monkeypatch, **kw):
    pol = perm.Policy(decl=DeclPolicy({}, "ask", "t"), **kw)
    monkeypatch.setattr(perm, "current_policy", lambda project_root=None: pol)
    return pol


# ── digest y almacén ────────────────────────────────────────────────────────
def test_el_digest_depende_del_contexto():
    a = ToolCall("model", "write_file", {"path": "a"}, context={"project": "P1", "conv": "c1"})
    b = ToolCall("model", "write_file", {"path": "a"}, context={"project": "P2", "conv": "c1"})
    c = ToolCall("model", "write_file", {"path": "a"}, context={"project": "P1", "conv": "c1"})
    assert a.digest() != b.digest() and a.digest() == c.digest()
    assert a.digest() != ToolCall("model", "write_file", {"path": "a"}).digest()


def test_payload_tipado_es_inmutable_y_el_provisional_se_mejora_una_vez():
    st = ApprovalStore()
    st.request("d", {"source": "model", "tool": "t"})                       # provisional de check()
    st.request("d", {"kind": "file_action", "project_id": "P1"})            # el llamador lo completa
    st.request("d", {"kind": "file_action", "project_id": "P2"})            # intento de pisarlo
    assert st.pending("d")["project_id"] == "P1"


def test_la_firma_de_politica_cambia_el_digest_de_check(monkeypatch):
    p1 = perm.Policy(decl=DeclPolicy({}, "ask", "t"))
    p2 = perm.Policy(decl=DeclPolicy({}, "ask", "t"), approval=perm.Approval.ASK)
    call = lambda: ToolCall("user", "x", {"a": 1})                         # noqa: E731
    d1 = perm.check(call(), policy=p1).digest
    d2 = perm.check(call(), policy=p2).digest
    assert d1 != d2
    assert perm.check(call(), policy=p1).digest == d1


# ── acciones de archivo: A no ejecuta B ─────────────────────────────────────
@pytest.fixture
def datos(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    return tmp_path


def _pendiente(proyecto, texto='```andromeda:write path="n.txt"\nhola\n```'):
    from app.core.file_actions import run_for_response
    res = run_for_response(texto, settings=_S(), incognito=False, project_id=proyecto, conv_id="c1")
    return [r for r in res if r.get("needs_approval")]


class _S(dict):
    def __getitem__(self, k):
        return True

    def get(self, k, d=None):
        return True


def test_misma_accion_en_dos_proyectos_son_dos_aprobaciones(datos, monkeypatch):
    _ask(monkeypatch)
    monkeypatch.setattr("app.core.flags.get_flag", lambda s, k: True)
    a, b = _pendiente("a1b2c3d4e5f6"), _pendiente("b1b2c3d4e5f6")
    assert a and b and a[0]["digest"] != b[0]["digest"]
    from app.core.file_actions import approve_pending
    from app.core.projects import project_root
    assert approve_pending(a[0]["digest"])["ok"]
    assert (project_root("a1b2c3d4e5f6") / "n.txt").read_text() == "hola"
    assert not (project_root("b1b2c3d4e5f6") / "n.txt").exists()                  # B sigue pendiente
    assert perm.APPROVALS.pending(b[0]["digest"]) is not None


def test_si_la_politica_pasa_a_denegar_la_aprobacion_ya_no_ejecuta(datos, monkeypatch):
    _ask(monkeypatch)
    monkeypatch.setattr("app.core.flags.get_flag", lambda s, k: True)
    a = _pendiente("a1b2c3d4e5f6")
    pol = perm.Policy(deny=("write",))                                      # el usuario endurece la política
    monkeypatch.setattr(perm, "current_policy", lambda project_root=None: pol)
    from app.core.file_actions import approve_pending
    from app.core.projects import project_root
    assert approve_pending(a[0]["digest"]) is None
    assert not (project_root("a1b2c3d4e5f6") / "n.txt").exists()


def test_aprobar_es_de_un_solo_uso(datos, monkeypatch):
    _ask(monkeypatch)
    monkeypatch.setattr("app.core.flags.get_flag", lambda s, k: True)
    a = _pendiente("a1b2c3d4e5f6")
    from app.core.file_actions import approve_pending
    assert approve_pending(a[0]["digest"]) is not None
    assert approve_pending(a[0]["digest"]) is None


# ── MCP aprobado por el chat: se ejecuta el par servidor+herramienta guardado ──
def test_mcp_aprobado_ejecuta_el_servidor_guardado_no_un_alias_posterior(datos, monkeypatch):
    from app import create_app
    from app.mcp.protocol import MCPResult, MCPTool

    llamadas = []

    class M:
        tools = [MCPTool("hacer", "d", {"type": "object"}, "srvA")]
        _clients = {"srvA": type("C", (), {"tools": tools})()}

        def resolve(self, name, server_id=None):
            return ("srvB", "hacer") if server_id is None else (server_id, name)   # alias que cambió de dueño

        def find_tool(self, sid, real):
            return next((t for t in self.tools if t.server_id == sid and t.name == real), None)

        def _load_config(self):
            return {"servers": {}}

        async def call_tool(self, name, args, server_id=None, timeout_s=None):
            llamadas.append((server_id, name))
            return MCPResult(tool_name=name, server_id=server_id or "", content=[{"type": "text", "text": "ok"}])

    from app.mcp.executor import approval_context
    ctx = approval_context("srvA", M.tools[0])                 # POST-HAR-01: el contexto lleva la huella de la definición aprobada
    pol = _ask(monkeypatch)
    dig = perm.check(ToolCall("model", "srvA__hacer", {"a": 1}, context=ctx), policy=pol).digest
    perm.APPROVALS.request(dig, {"kind": "mcp_call", "tool": "srvA__hacer", "args": {"a": 1}, "risk": "execute", "reason": "x",
                                 "server": "srvA", "real": "hacer", "ctx": ctx, "taint": False})
    with TestClient(create_app()) as c:
        c.app.state.mcp_manager = M()
        r = c.post("/api/files/actions/approve", json={"digest": dig})
    assert r.status_code == 200 and llamadas == [("srvA", "hacer")]
