"""AME-017/018 — acciones de interfaces MCP: validador común + herramienta del servidor; revocación de sesiones."""
import asyncio
from types import SimpleNamespace

import pytest

from app.mcp import apps as A


class T:
    def __init__(self, schema, name="panel", desc="d"):
        self.input_schema, self.name, self.description = schema, name, desc


SCH = {"type": "object", "additionalProperties": False, "required": ["q"],
       "properties": {"q": {"type": "string", "enum": ["a", "b"]}, "n": {"type": "integer"},
                      "o": {"type": "object", "required": ["z"], "properties": {"z": {"type": "boolean"}}}}}


def test_validacion_enum_extra_anidados_y_bool_no_entero():
    t = T(SCH)
    assert A.validate_args(t, {"q": "a"})
    assert not A.validate_args(t, {"q": "c"})                   # enum
    assert not A.validate_args(t, {"q": "a", "extra": 1})       # additionalProperties
    assert not A.validate_args(t, {"q": "a", "o": {}})          # requerido anidado
    assert not A.validate_args(t, {"q": "a", "o": {"z": 1}})    # tipo anidado
    assert not A.validate_args(t, {"q": "a", "n": True})        # bool ≠ integer
    assert not A.validate_args(t, ["q"])
    assert A.validate_args(T({}), {"lo": "que sea"})            # sin esquema: nada que exigir


class FakeClient:
    connected = True

    def __init__(self, tools):
        self.tools = tools


class FakeMgr:
    def __init__(self, client, sid="srv"):
        self._clients = {sid: client}
        self.blocked = {}

    def find_tool(self, sid, name):
        c = self._clients.get(sid)
        return next((t for t in (c.tools if c else []) if t.name == name), None)


def _sesion(mgr, tool):
    S = A.AppSessions()
    c = mgr._clients["srv"]
    S._s["x"] = {"id": "x", "owner": "o", "project": "", "server_id": "srv", "tool": tool.name, "uri": "ui://a", "html": "<p>",
                 "created": __import__("time").time(), "calls": 0, "_client": c, "_fp": A._tool_fp(tool)}
    return S


def test_revocacion_por_reconexion_cambio_de_huella_y_bloqueo():
    t = T(SCH)
    mgr = FakeMgr(FakeClient([t]))
    S = _sesion(mgr, t)
    assert S.html("x", mgr) == "<p>"
    mgr._clients["srv"] = FakeClient([t])                       # reconexión = otra conexión
    with pytest.raises(A.AppError) as e:
        S.html("x", mgr)
    assert e.value.status == 410 and S.count() == 0
    t2 = T(SCH)
    mgr = FakeMgr(FakeClient([t2]))
    S = _sesion(mgr, t2)
    t2.description = "cambiada"                                 # misma conexión, definición distinta
    with pytest.raises(A.AppError):
        S.ensure_live(mgr, S._s["x"])
    t3 = T(SCH)
    mgr = FakeMgr(FakeClient([t3]))
    S = _sesion(mgr, t3)
    mgr.blocked = {"srv": {"panel": {}}}
    with pytest.raises(A.AppError):
        S.ensure_live(mgr, S._s["x"])


def test_revoke_server_y_cliente_desconectado():
    t = T(SCH)
    mgr = FakeMgr(FakeClient([t]))
    S = _sesion(mgr, t)
    mgr._clients["srv"].connected = False
    with pytest.raises(A.AppError):
        S.ensure_live(mgr, S._s["x"])
    S = _sesion(FakeMgr(FakeClient([t])), t)
    assert S.revoke_server("srv") == 1 and S.revoke_server("srv") == 0
