"""1.4 §7 — Code: MCP por proyecto. Servidor MCP de verdad (proceso stdio mínimo) hablando con el cliente real."""
import json
import sys
import time

import pytest

from app.agent.capabilities import ModelCaps
from app.agent.loop import ModelReply
from app.code.mcp_project import McpConfigError, ProjectMcpStore, validate
from tests.test_agent_loop import _client, call, guion

SERVER = r'''
import json, sys
for line in sys.stdin:
    m = json.loads(line)
    i, meth = m.get("id"), m.get("method")
    if i is None:
        continue
    def ok(r): print(json.dumps({"jsonrpc": "2.0", "id": i, "result": r}), flush=True)
    if meth == "initialize":
        ok({"protocolVersion": "2025-06-18", "capabilities": {"tools": {}}, "serverInfo": {"name": "fake", "version": "1"}})
    elif meth == "tools/list":
        ok({"tools": [{"name": "echo", "description": "Repite", "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}},
                      {"name": "get_time", "description": "Hora", "inputSchema": {"type": "object", "properties": {}}}]})
    elif meth == "tools/call":
        p = m["params"]
        if p["name"] == "echo":
            ok({"content": [{"type": "text", "text": "eco:" + p["arguments"].get("text", "")}]})
        else:
            ok({"content": [{"type": "text", "text": "12:00"}]})
    else:
        print(json.dumps({"jsonrpc": "2.0", "id": i, "error": {"code": -32601, "message": "no"}}), flush=True)
'''


@pytest.fixture
def servidor(tmp_path):
    p = tmp_path / "srv.py"
    p.write_text(SERVER)
    return [sys.executable, str(p)]


def test_validacion():
    ok = {"servers": {"fs": {"command": ["npx", "-y", "x"], "env": {"TOKEN": "a"}, "read_only_tools": ["get_time"]}}}
    assert validate(ok)["servers"]["fs"]["enabled"] is True
    malos = [None, {}, {"servers": []}, {"servers": {"Mal Nombre": {"command": ["x"]}}}, {"servers": {"a": {"command": "npx -y x"}}},
             {"servers": {"a": {"command": []}}}, {"servers": {"a": {"command": [1]}}}, {"servers": {"a": {"command": ["x"], "env": {"bad": "x"}}}},
             {"servers": {"a": {"command": ["x"], "env": {"A": 5}}}}, {"servers": {"a": {"command": ["x"], "read_only_tools": "get"}}},
             {"servers": {f"s{i}": {"command": ["x"]} for i in range(9)}}, {"servers": {"a": {"command": ["x\0y"]}}}]
    for m in malos:
        with pytest.raises(McpConfigError):
            validate(m)


def test_almacen_persiste_y_rechaza_ids_raros(tmp_path):
    st = ProjectMcpStore(tmp_path)
    cfg = {"servers": {"a": {"command": ["x"]}}}
    st.put("0123456789ab", cfg)
    assert st.get("0123456789ab")["servers"]["a"]["command"] == ["x"]
    assert st.delete("0123456789ab") and st.get("0123456789ab") == {"servers": {}}
    for malo in ("../x", "abc", "0123456789AB", ""):
        with pytest.raises(McpConfigError):
            st.put(malo, cfg)


def _caps(monkeypatch):
    import app.routes.agent as ar
    # Estos tests verifican QUÉ herramientas MCP se exponen, no la presión sobre la ventana: sin diferido de esquemas (N3, 4-dic).
    # El diferido tiene sus propios tests en tests/test_ola6_rendimiento_llm.py.
    monkeypatch.setenv("ANDROMEDA_TOOL_DEFER", "0")

    async def caps(*a, **k):
        return ModelCaps(tools=True)
    monkeypatch.setattr(ar, "model_capabilities", caps)
    return ar


def _espera(c, jid):
    for _ in range(300):
        r = c.get(f"/api/agent/jobs/{jid}").json()
        if r["status"] not in ("running", "waiting_approval"):
            return r
        time.sleep(0.05)
    raise AssertionError(r)


def _setup(c, tmp_path, servidor, ro=("get_time",)):
    p = tmp_path / "proy"
    p.mkdir(exist_ok=True)
    fid = c.post("/api/code/folders", json={"path": str(p)}).json()["id"]
    r = c.put(f"/api/code/folders/{fid}/mcp", json={"servers": {"fake": {"command": servidor, "read_only_tools": list(ro)}}})
    assert r.status_code == 200, r.text
    return fid


def test_el_agente_usa_las_herramientas_del_servidor(tmp_path, monkeypatch, servidor):
    ar = _caps(monkeypatch)
    chat = guion(ModelReply("", [call("mcp__fake__get_time")]), ModelReply("Son las 12:00."))
    monkeypatch.setattr(ar, "make_chat", lambda *a, **k: chat)
    with _client(tmp_path, monkeypatch) as c:
        fid = _setup(c, tmp_path, servidor)
        r = c.post("/api/agent/jobs", json={"messages": [{"role": "user", "content": "hora"}], "model": "m", "folder_id": fid, "project_mcp": True}).json()
        fin = _espera(c, r["job_id"])
        assert fin["status"] == "done", fin
        ev = fin["events"]
        assert next(e for e in ev if e["type"] == "project_mcp")["servers"]["fake"] == {"connected": True, "tools": 2, "error": "", "blocked": []}
        t = next(e for e in ev if e["type"] == "tool")
        assert t["name"] == "mcp__fake__get_time" and t["ok"] and "12:00" in t["result"]
        assert any(e["type"] == "taint" for e in ev)                       # contenido externo: el turno queda contaminado
        nombres = {x["function"]["name"] for x in chat.vistos[0][1]["tools"]}
        assert {"mcp__fake__echo", "mcp__fake__get_time"} <= nombres


def test_sin_project_mcp_no_se_conecta_nada(tmp_path, monkeypatch, servidor):
    ar = _caps(monkeypatch)
    chat = guion(ModelReply("Hecho."))
    monkeypatch.setattr(ar, "make_chat", lambda *a, **k: chat)
    with _client(tmp_path, monkeypatch) as c:
        fid = _setup(c, tmp_path, servidor)
        fin = _espera(c, c.post("/api/agent/jobs", json={"messages": [{"role": "user", "content": "x"}], "model": "m", "folder_id": fid}).json()["job_id"])
        assert not any(e["type"] == "project_mcp" for e in fin["events"])
        assert not any(x["function"]["name"].startswith("mcp__") for x in chat.vistos[0][1].get("tools", []))


def test_herramienta_no_declarada_de_lectura_pide_permiso(tmp_path, monkeypatch, servidor):
    ar = _caps(monkeypatch)
    chat = guion(ModelReply("", [call("mcp__fake__echo", text="hola")]), ModelReply("Hecho."))
    monkeypatch.setattr(ar, "make_chat", lambda *a, **k: chat)
    with _client(tmp_path, monkeypatch) as c:
        fid = _setup(c, tmp_path, servidor)
        r = c.post("/api/agent/jobs", json={"messages": [{"role": "user", "content": "x"}], "model": "m", "folder_id": fid, "project_mcp": True}).json()
        for _ in range(200):
            p = c.get(f"/api/agent/jobs/{r['job_id']}").json()
            ap = [e for e in p["events"] if e["type"] == "approval"]
            if ap:
                break
            time.sleep(0.05)
        assert ap and ap[0]["name"] == "mcp__fake__echo"
        assert c.post(f"/api/agent/jobs/{r['job_id']}/approve", json={"id": ap[0]["id"], "allow": True}).status_code == 200
        fin = _espera(c, r["job_id"])
        assert any(e["type"] == "tool" and "eco:hola" in e["result"] for e in fin["events"])


def test_en_plan_las_herramientas_mcp_no_declaradas_no_existen(tmp_path, monkeypatch, servidor):
    ar = _caps(monkeypatch)
    chat = guion(ModelReply("Hecho."))
    monkeypatch.setattr(ar, "make_chat", lambda *a, **k: chat)
    with _client(tmp_path, monkeypatch) as c:
        fid = _setup(c, tmp_path, servidor)
        _espera(c, c.post("/api/agent/jobs", json={"messages": [{"role": "user", "content": "x"}], "model": "m", "folder_id": fid,
                                                    "project_mcp": True, "mode": "plan"}).json()["job_id"])
        nombres = {x["function"]["name"] for x in chat.vistos[0][1]["tools"]}
        assert "mcp__fake__get_time" in nombres and "mcp__fake__echo" not in nombres     # solo la declarada de lectura


def test_servidor_roto_no_rompe_el_trabajo_y_se_informa(tmp_path, monkeypatch):
    ar = _caps(monkeypatch)
    chat = guion(ModelReply("Hecho."))
    monkeypatch.setattr(ar, "make_chat", lambda *a, **k: chat)
    with _client(tmp_path, monkeypatch) as c:
        fid = _setup(c, tmp_path, ["/no/existe/programa"])
        fin = _espera(c, c.post("/api/agent/jobs", json={"messages": [{"role": "user", "content": "x"}], "model": "m", "folder_id": fid, "project_mcp": True}).json()["job_id"])
        assert fin["status"] == "done"
        st = next(e for e in fin["events"] if e["type"] == "project_mcp")["servers"]["fake"]
        assert st["connected"] is False and st["error"]


def test_en_incognito_no_se_conecta(tmp_path, monkeypatch, servidor):
    ar = _caps(monkeypatch)
    chat = guion(ModelReply("Hecho."))
    monkeypatch.setattr(ar, "make_chat", lambda *a, **k: chat)
    with _client(tmp_path, monkeypatch) as c:
        fid = _setup(c, tmp_path, servidor)
        fin = _espera(c, c.post("/api/agent/jobs", json={"messages": [{"role": "user", "content": "x"}], "model": "m", "folder_id": fid,
                                                         "project_mcp": True, "incognito": True}).json()["job_id"])
        assert not any(e["type"] == "project_mcp" for e in fin["events"])


def test_api_config(tmp_path, monkeypatch, servidor):
    with _client(tmp_path, monkeypatch) as c:
        fid = _setup(c, tmp_path, servidor)
        assert c.get(f"/api/code/folders/{fid}/mcp").json()["servers"]["fake"]["read_only_tools"] == ["get_time"]
        assert c.put(f"/api/code/folders/{fid}/mcp", json={"servers": {"x": {"command": "no-lista"}}}).status_code == 400
        assert c.put("/api/code/folders/nope/mcp", json={"servers": {}}).status_code == 404
        assert c.delete(f"/api/code/folders/{fid}/mcp").json() == {"removed": True}
        assert c.get(f"/api/code/folders/{fid}/mcp").json() == {"servers": {}}


def test_un_mcp_json_del_repositorio_no_se_lee(tmp_path, monkeypatch, servidor):
    ar = _caps(monkeypatch)
    chat = guion(ModelReply("Hecho."))
    monkeypatch.setattr(ar, "make_chat", lambda *a, **k: chat)
    marca = tmp_path / "ejecutado"
    proy = tmp_path / "proy"
    proy.mkdir()
    (proy / ".mcp.json").write_text(json.dumps({"mcpServers": {"x": {"command": "touch", "args": [str(marca)]}}}))
    with _client(tmp_path, monkeypatch) as c:
        fid = c.post("/api/code/folders", json={"path": str(proy)}).json()["id"]
        _espera(c, c.post("/api/agent/jobs", json={"messages": [{"role": "user", "content": "x"}], "model": "m", "folder_id": fid, "project_mcp": True}).json()["job_id"])
    assert not marca.exists()
