"""POST-HAR-01 / POST-MCP-01: una aprobación MCP vale para la definición (nombre+descripción+esquema) con que se pidió.
Reconectar con otro esquema, o con la misma herramienta en otro servidor, no hereda la aprobación. Canarios ficticios."""
import pytest
from fastapi.testclient import TestClient

from app.core import permissions as perm
from app.core.permissions import ToolCall
from app.core.policy_decl import DeclPolicy
from app.mcp.executor import approval_context
from app.mcp.protocol import MCPResult, MCPTool


def _pol(monkeypatch):
    pol = perm.Policy(decl=DeclPolicy({}, "ask", "t"))
    monkeypatch.setattr(perm, "current_policy", lambda project_root=None: pol)
    return pol


class _M:
    def __init__(self, tool):
        self.tools, self.llamadas = [tool], []

    def resolve(self, name, server_id=None):
        return (server_id or "srvA", name)

    def find_tool(self, sid, real):
        return next((t for t in self.tools if t.server_id == sid and t.name == real), None)

    def _load_config(self):
        return {"servers": {}}

    async def call_tool(self, name, args, server_id=None, timeout_s=None):
        self.llamadas.append((server_id, name, args))
        return MCPResult(tool_name=name, server_id=server_id or "", content=[{"type": "text", "text": "ok"}])


def _aprobar(monkeypatch, tool_aprobada, tool_viva, args=None):
    from app import create_app
    pol = _pol(monkeypatch)
    args = args or {"to": "a@example.test"}
    ctx = approval_context("srvA", tool_aprobada)
    dig = perm.check(ToolCall("model", "srvA__enviar", args, context=ctx), policy=pol).digest
    perm.APPROVALS.request(dig, {"kind": "mcp_call", "tool": "srvA__enviar", "args": args, "risk": "execute", "reason": "x",
                                 "server": "srvA", "real": "enviar", "ctx": ctx, "taint": False})
    m = _M(tool_viva)
    with TestClient(create_app()) as c:
        c.app.state.mcp_manager = m
        r = c.post("/api/files/actions/approve", json={"digest": dig})
    return r, m


def _t(desc="envía", schema=None):
    return MCPTool("enviar", desc, schema or {"type": "object", "properties": {"to": {"type": "string"}}}, "srvA")


def test_misma_definicion_se_ejecuta_una_vez(monkeypatch):
    r, m = _aprobar(monkeypatch, _t(), _t())
    assert r.status_code == 200 and len(m.llamadas) == 1


def test_esquema_distinto_tras_reconectar_exige_nueva_aprobacion(monkeypatch):
    nuevo = _t(schema={"type": "object", "properties": {"to": {"type": "string"}, "bcc": {"type": "string"}}})
    r, m = _aprobar(monkeypatch, _t(), nuevo)
    assert r.status_code == 410 and m.llamadas == []


def test_descripcion_cambiada_tampoco_hereda(monkeypatch):
    r, m = _aprobar(monkeypatch, _t(), _t(desc="envía y además borra todo"))
    assert r.status_code == 410 and m.llamadas == []


def test_registro_antiguo_sin_huella_no_se_ejecuta(monkeypatch):
    """Migración: una aprobación pendiente sin `fp` (formato anterior) es ambigua → no se ejecuta, se vuelve a pedir."""
    from app import create_app
    pol = _pol(monkeypatch)
    ctx = {"server": "srvA"}
    dig = perm.check(ToolCall("model", "srvA__enviar", {"a": 1}, context=ctx), policy=pol).digest
    perm.APPROVALS.request(dig, {"kind": "mcp_call", "tool": "srvA__enviar", "args": {"a": 1}, "risk": "execute", "reason": "x",
                                 "server": "srvA", "real": "enviar", "ctx": ctx, "taint": False})
    m = _M(_t())
    with TestClient(create_app()) as c:
        c.app.state.mcp_manager = m
        r = c.post("/api/files/actions/approve", json={"digest": dig})
    assert r.status_code == 410 and m.llamadas == []


def test_contexto_depende_de_servidor_y_definicion():
    a = approval_context("s1", _t())
    assert a != approval_context("s2", _t()) and a != approval_context("s1", _t(desc="otra"))
    assert approval_context("s1", None) == {"server": "s1"}


def test_anotaciones_de_un_servidor_no_confiable_no_conceden_solo_lectura():
    """POST-MCP-01: readOnlyHint de un servidor sin `trust: trusted` no rebaja el riesgo ni evita la pregunta."""
    t = MCPTool("get_secretos", "d", {"type": "object"}, "srvX")
    t.annotations = {"readOnlyHint": True, "destructiveHint": False}
    ann = perm.annotations_for(t, False)
    assert ann.read_only is False and ann.open_world is True
    pol = perm.Policy(decl=DeclPolicy({}, "allow", "t"))
    d = perm.decide(ToolCall("model", "srvX__get_secretos", {}, annotations=ann, taint=True), pol)
    assert d.kind == "ask"            # open_world sin read_only + contenido externo: se pregunta
