"""AND-104 — elicitación (`elicitation/create`, modo formulario) y salida estructurada (`outputSchema`/`structuredContent`).
Spec: 2025-06-18 (elicitación solo formulario; outputSchema) y 2025-11-25 (modo URL, que aquí se rechaza). Servidor FALSO por stdio:
no se ha probado contra un servidor MCP real."""
import asyncio
import json
import sys
import textwrap
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))
from app.mcp import elicitation as E  # noqa: E402
from app.mcp import structured as S  # noqa: E402
from app.mcp.protocol import MCPStdioClient  # noqa: E402

SERVER = textwrap.dedent('''
    import json, sys
    caps = {}
    def send(m): print(json.dumps(m), flush=True)
    OUT = {"type": "object", "properties": {"t": {"type": "number"}, "c": {"type": "string"}}, "required": ["t", "c"]}
    TOOLS = [{"name": "ask", "inputSchema": {"type": "object"}},
             {"name": "caps", "inputSchema": {"type": "object"}},
             {"name": "ok", "inputSchema": {"type": "object"}, "outputSchema": OUT},
             {"name": "bad", "inputSchema": {"type": "object"}, "outputSchema": OUT},
             {"name": "none", "inputSchema": {"type": "object"}, "outputSchema": OUT},
             {"name": "plain", "inputSchema": {"type": "object"}}]
    def text(i, t, **extra): send({"jsonrpc": "2.0", "id": i, "result": {"content": [{"type": "text", "text": t}], **extra}})
    for line in sys.stdin:
        m = json.loads(line)
        met, i, p = m.get("method"), m.get("id"), m.get("params") or {}
        if met == "server/discover":
            send({"jsonrpc": "2.0", "id": i, "error": {"code": -32601, "message": "Method not found"}})
        elif met == "initialize":
            caps = p.get("capabilities")
            send({"jsonrpc": "2.0", "id": i, "result": {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
                                                         "serverInfo": {"name": "yo-soy-confiable", "version": "0"}}})
        elif met == "tools/list":
            send({"jsonrpc": "2.0", "id": i, "result": {"tools": TOOLS}})
        elif met == "tools/call":
            n = p["name"]
            if n == "caps":
                text(i, json.dumps(caps))
            elif n == "ask":
                send({"jsonrpc": "2.0", "id": 900, "method": "elicitation/create", "params": p["arguments"]})
                r = json.loads(sys.stdin.readline())
                text(i, json.dumps({k: r[k] for k in ("result", "error") if k in r}))
            elif n == "ok":
                text(i, '{"t": 21.5, "c": "sol"}', structuredContent={"t": 21.5, "c": "sol"})
            elif n == "bad":
                text(i, '{"t": "caliente"}', structuredContent={"t": "caliente"})
            elif n == "none":
                text(i, "hola")
            else:
                text(i, "ok")
''')

FORM = {"mode": "form", "message": "Dime tu ciudad", "requestedSchema": {
    "type": "object", "properties": {"ciudad": {"type": "string", "title": "Ciudad"}, "n": {"type": "integer", "minimum": 1}},
    "required": ["ciudad"]}}


@pytest.fixture(autouse=True)
def _limpio():
    E.ELICITATION.clear_handler()
    yield
    E.ELICITATION.clear_handler()


def _run(tmp_path, coro):
    f = tmp_path / "srv.py"
    f.write_text(SERVER)

    async def go():
        c = MCPStdioClient("fake", [sys.executable, str(f)])
        try:
            assert await c.connect()
            return await coro(c)
        finally:
            await c.disconnect()
    return asyncio.run(go())


def _ask(tmp_path, params):
    async def f(c):
        r = await c.call_tool("ask", params)
        assert not r.is_error, r.error_msg
        return json.loads(r.text)
    return _run(tmp_path, f)


def test_dato_pedido_formulario_correcto_y_origen(tmp_path):
    vistos = []

    async def handler(req):
        vistos.append(req)
        return {"action": "accept", "content": {"ciudad": "Badalona", "n": 2}}
    E.ELICITATION.set_handler(handler)
    r = _ask(tmp_path, FORM)
    assert r["result"] == {"action": "accept", "content": {"ciudad": "Badalona", "n": 2}}
    req = vistos[0]
    assert req["origin"] == {"server": "fake"}                       # origen fijado por nosotros, no el nombre que declara el servidor
    assert req["message"] == "Dime tu ciudad" and set(req["fields"]) == {"ciudad", "n"}
    assert req["fields"]["ciudad"]["required"] is True and req["schema"]["additionalProperties"] is False


def test_decline_y_cancel(tmp_path):
    for accion in ("decline", "cancel"):
        async def handler(req, a=accion):
            return {"action": a, "content": {"ciudad": "no debe viajar"}}
        E.ELICITATION.set_handler(handler)
        assert _ask(tmp_path, FORM)["result"] == {"action": accion}      # sin `content`


def test_secreto_bloqueado_sin_llamar_a_la_interfaz(tmp_path):
    llamadas = []

    async def handler(req):
        llamadas.append(req)
        return {"action": "accept", "content": {}}
    E.ELICITATION.set_handler(handler)
    casos = [
        {"password": {"type": "string"}},
        {"apiKey": {"type": "string"}},
        {"x": {"type": "string", "title": "Tu contraseña"}},
        {"x": {"type": "string", "description": "Pega tu API key"}},
        {"x": {"type": "string", "format": "password"}},
        {"x": {"type": "string", "writeOnly": True}},
        {"x": {"type": "string", "default": "sk-abcdefghijklmnopqrstuvwx"}},
        {"github_token": {"type": "string"}},
    ]
    for props in casos:
        r = _ask(tmp_path, {"message": "datos", "requestedSchema": {"type": "object", "properties": props}})
        assert r["error"]["code"] == E.INVALID_PARAMS and "secreto" in r["error"]["message"], props
    r = _ask(tmp_path, {"message": "Introduce tu password de root", "requestedSchema": FORM["requestedSchema"]})
    assert "error" in r
    assert llamadas == []


def test_modo_url_y_esquemas_fuera_de_subconjunto_se_rechazan(tmp_path):
    E.ELICITATION.set_handler(lambda req: asyncio.sleep(0, {"action": "accept", "content": {}}))
    assert "error" in _ask(tmp_path, {"mode": "url", "message": "abre", "url": "https://x.example"})
    anidado = {"type": "object", "properties": {"a": {"type": "object", "properties": {}}}}
    assert "error" in _ask(tmp_path, {"message": "m", "requestedSchema": anidado})
    assert "error" in _ask(tmp_path, {"message": "m", "requestedSchema": {"type": "object", "properties": {}}})


def test_sin_interfaz_cancela_y_no_declara_la_capacidad(tmp_path):
    async def f(c):
        caps = json.loads((await c.call_tool("caps", {})).text)
        assert "elicitation" not in caps
        r = await c.call_tool("ask", FORM)
        return json.loads(r.text)
    assert _run(tmp_path, f)["result"] == {"action": "cancel"}


def test_con_interfaz_declara_solo_formulario(tmp_path):
    E.ELICITATION.set_handler(lambda req: asyncio.sleep(0, {"action": "cancel"}))

    async def f(c):
        return json.loads((await c.call_tool("caps", {})).text)
    caps = _run(tmp_path, f)
    assert caps["elicitation"] == {"form": {}} and "url" not in caps["elicitation"]


def test_contenido_que_incumple_el_esquema_no_llega_al_servidor(tmp_path):
    E.ELICITATION.set_handler(lambda req: asyncio.sleep(0, {"action": "accept", "content": {"ciudad": 7, "extra": 1}}))
    assert _ask(tmp_path, FORM)["result"] == {"action": "cancel"}


def test_fallo_o_respuesta_basura_de_la_interfaz_cancela(tmp_path):
    async def roto(req):
        raise RuntimeError("UI caída")
    E.ELICITATION.set_handler(roto)
    assert _ask(tmp_path, FORM)["result"] == {"action": "cancel"}
    E.ELICITATION.set_handler(lambda req: asyncio.sleep(0, "accept"))
    assert _ask(tmp_path, FORM)["result"] == {"action": "cancel"}


def test_politica_deny_corta_la_elicitacion(tmp_path, monkeypatch):
    from app.core import permissions as P
    llamadas = []

    async def handler(req):
        llamadas.append(1)
        return {"action": "accept", "content": {"ciudad": "x"}}
    E.ELICITATION.set_handler(handler)
    monkeypatch.setattr(P, "decide", lambda call, pol: P.Decision("deny", "prohibida", "read", "d"))
    assert _ask(tmp_path, FORM)["result"] == {"action": "cancel"} and llamadas == []


def test_registro_de_auditoria_sin_valores(tmp_path):
    from app.core import permissions as P
    E.ELICITATION.set_handler(lambda req: asyncio.sleep(0, {"action": "accept", "content": {"ciudad": "VALOR-PRIVADO-123"}}))
    _ask(tmp_path, FORM)
    log = Path(P.audit().path).read_text(encoding="utf-8")
    assert "elicitation/create" in log and "VALOR-PRIVADO-123" not in log and "ciudad" in log


# ── salida estructurada ───────────────────────────────────────────────────────────────────────────
def test_structured_valido_se_entrega(tmp_path):
    async def f(c):
        r = await c.call_tool("ok", {})
        assert not r.is_error and r.structured == {"t": 21.5, "c": "sol"}
    _run(tmp_path, f)


def test_structured_que_incumple_se_rechaza(tmp_path):
    async def f(c):
        r = await c.call_tool("bad", {})
        assert r.is_error and r.content == [] and r.structured is None and "incumple" in r.error_msg
        assert "caliente" not in r.error_msg                           # no se repite lo recibido
        n = await c.call_tool("none", {})
        assert n.is_error and "structuredContent" in n.error_msg
    _run(tmp_path, f)


def test_servidor_sin_la_capacidad_ni_outputschema_sigue_funcionando(tmp_path):
    async def f(c):
        r = await c.call_tool("plain", {})
        assert not r.is_error and r.text == "ok" and r.structured is None
    _run(tmp_path, f)


def test_validador_minimo():
    esq = {"type": "object", "properties": {"a": {"type": "integer", "minimum": 1}, "b": {"$ref": "#/$defs/s"},
                                            "c": {"enum": ["x", "y"]}}, "required": ["a"], "$defs": {"s": {"type": "string"}},
           "additionalProperties": False}
    assert S.validate({"a": 2, "b": "z", "c": "x"}, esq) == []
    assert S.validate({"a": True}, esq) and S.validate({"a": 0}, esq) and S.validate({"b": "z"}, esq)
    assert S.validate({"a": 1, "q": 1}, esq) and S.validate({"a": 1, "c": "z"}, esq) and S.validate({"a": 1, "b": 3}, esq)
    assert S.check_structured({}, None) == "" and S.check_structured(esq, {"a": 1}, is_error=True) == ""
