"""NEW-03 — tareas asíncronas MCP contra un servidor falso local (sin red)."""
import asyncio
import json
import sys
from pathlib import Path

import pytest

from app.mcp import tasks as T
from app.mcp.protocol import MCPStdioClient

FAKE = str(Path(__file__).parent / "fixtures" / "fake_mcp_tasks_server.py")


def _run(tmp_path, modo, fn):
    estado = tmp_path / f"srv-{modo}.json"

    async def go():
        clients = {}

        async def conecta():
            c = MCPStdioClient("srv", [sys.executable, FAKE, modo, str(estado)])
            assert await c.connect()
            clients["srv"] = c
            return c

        c = await conecta()
        st = T.MCPTaskStore(tmp_path / "tareas.json", lambda sid: clients.get(sid))
        try:
            return await fn(st, c, clients, conecta, estado)
        finally:
            for x in clients.values():
                await x.disconnect()
    return asyncio.run(go())


def _tool(c, name):
    return next(t for t in c.tools if t.name == name)


def _srv(estado):
    return json.loads(Path(estado).read_text(encoding="utf-8"))


def test_soporte_se_lee_de_capacidades_negociadas_no_del_nombre(tmp_path):
    async def f(st, c, *_):
        assert T.support(c)["supported"] and T.support(c)["cancel"]
        assert T.tool_mode(_tool(c, "lento")) == "optional" and T.tool_mode(_tool(c, "rapido")) == "forbidden"
        with pytest.raises(T.TaskError) as e:                      # herramienta sin taskSupport: no se finge
            await st.start("anon", "srv", _tool(c, "rapido"), {})
        assert e.value.key == "err.mcp_tasks_unsupported"
    _run(tmp_path, "tasks", f)


def test_servidor_sin_soporte_explica_la_limitacion(tmp_path):
    async def f(st, c, clients, conecta, estado):
        assert T.support(c)["supported"] is False
        with pytest.raises(T.TaskError) as e:
            await st.start("anon", "srv", _tool(c, "lento"), {})
        assert e.value.key == "err.mcp_tasks_unsupported" and not Path(estado).exists()   # ni siquiera se llama
    _run(tmp_path, "notasks", f)


def test_progreso_resultado_unico_y_dueno(tmp_path):
    async def f(st, c, clients, conecta, estado):
        v = await st.start("u:1", "srv", _tool(c, "lento"), {"steps": 2})
        assert v["status"] == "working" and v["remote_id"] == "t1" and "owner" not in v
        with pytest.raises(T.TaskError) as e:
            await st.result("u:1", v["id"])
        assert e.value.key == "err.mcp_task_not_ready"
        assert (await st.refresh("u:1", v["id"]))["status"] == "working"
        assert (await st.refresh("u:1", v["id"]))["status"] == "completed"
        r1 = await st.result("u:1", v["id"])
        r2 = await st.result("u:1", v["id"])
        assert r1["result"]["text"] == "hecho t1" == r2["result"]["text"]
        s = _srv(estado)
        assert s["results"] == 1 and s["calls"] == 1             # recuperar no duplica ni la tarea ni la petición
        for op in (st.get, st.refresh, st.result, st.cancel):    # otra cuenta: como si no existiera
            with pytest.raises(T.TaskError) as e:
                r = op("u:2", v["id"])
                await r if asyncio.iscoroutine(r) else r
            assert e.value.status == 404
        assert st.list("u:2") == [] and len(st.list("u:1")) == 1
    _run(tmp_path, "tasks", f)


def test_cancelar_solicitado_no_es_confirmado(tmp_path):
    async def f(st, c, clients, conecta, estado):
        v = await st.start("anon", "srv", _tool(c, "lento"), {"steps": 5, "slowcancel": True})
        x = await st.cancel("anon", v["id"])
        assert x["cancel"] == "requested" and x["status"] == "working"
        y = await st.refresh("anon", v["id"])
        assert y["status"] == "cancelled" and y["cancel"] == "confirmed"
        with pytest.raises(T.TaskError) as e:
            await st.cancel("anon", v["id"])
        assert e.value.key == "err.mcp_task_finished"
        w = await st.start("anon", "srv", _tool(c, "lento"), {"steps": 5})
        assert (await st.cancel("anon", w["id"]))["cancel"] == "confirmed"
    _run(tmp_path, "tasks", f)


def test_desconexion_y_reinicio_no_son_fracaso_ni_repiten_efecto(tmp_path):
    async def f(st, c, clients, conecta, estado):
        v = await st.start("anon", "srv", _tool(c, "lento"), {"steps": 2})
        await c.disconnect()
        r = await st.refresh("anon", v["id"])
        assert r["status"] == "working" and r["reachable"] is False
        with pytest.raises(T.TaskError) as e:
            await st.cancel("anon", v["id"])
        assert e.value.key == "err.mcp_unavailable" and st.get("anon", v["id"])["cancel"] == "none"
        # reinicio de Andromeda: el diario la recupera sin contacto; el servidor (reiniciado) conserva su estado
        st2 = T.MCPTaskStore(tmp_path / "tareas.json", lambda sid: clients.get(sid))
        assert st2.get("anon", v["id"])["reachable"] is False
        await conecta()
        await st2.refresh("anon", v["id"])
        assert (await st2.refresh("anon", v["id"]))["status"] == "completed"
        assert _srv(estado)["calls"] == 1                         # nunca se repitió tools/call
    _run(tmp_path, "tasks", f)


def test_expiracion_y_tarea_olvidada_por_el_servidor(tmp_path):
    async def f(st, c, clients, conecta, estado):
        v = await st.start("anon", "srv", _tool(c, "lento"), {"expira": True, "steps": 9})
        await asyncio.sleep(0.01)
        assert st.get("anon", v["id"])["expired"] is True
        s = _srv(estado)
        s["tasks"].clear()
        Path(estado).write_text(json.dumps(s), encoding="utf-8")
        await c.disconnect()
        await conecta()                                           # servidor reiniciado sin la tarea
        r = await st.refresh("anon", v["id"])
        assert r.get("status_unknown") is True and r["status"] == "working"   # desconocida, no «fallida»
    _run(tmp_path, "tasks", f)


def test_rutas_http_de_tareas(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app import create_app
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    estado = tmp_path / "srv.json"
    with TestClient(create_app()) as cli:
        mgr = cli.app.state.mcp_manager
        c = MCPStdioClient("srv", [sys.executable, FAKE, "tasks", str(estado)])
        assert cli.portal.call(c.connect)
        mgr._clients["srv"] = c
        T._STORE = None
        try:
            assert cli.get("/api/mcp/tasks").json() == {"tasks": []}
            r = cli.post("/api/mcp/tasks", json={"server_id": "srv", "tool": "rapido", "arguments": {}})
            assert r.status_code in (403, 404, 409) and r.json().get("error_key") or r.json().get("needs_approval")
            r = cli.post("/api/mcp/tasks", json={"server_id": "srv", "tool": "lento", "arguments": {"steps": 1}})
            if r.status_code == 409 and r.json().get("needs_approval"):
                pytest.skip("la política local pide aprobación para este servidor")
            assert r.status_code == 200, r.text
            tid = r.json()["task"]["id"]
            assert cli.get(f"/api/mcp/tasks/{tid}").json()["task"]["status"] == "working"
            assert cli.get(f"/api/mcp/tasks/{tid}/result").json()["error_key"] == "err.mcp_task_not_ready"
            assert cli.post(f"/api/mcp/tasks/{tid}/refresh").json()["task"]["status"] == "completed"
            assert cli.get(f"/api/mcp/tasks/{tid}/result").json()["result"]["text"] == "hecho t1"
            assert cli.post(f"/api/mcp/tasks/{tid}/cancel").json()["error_key"] == "err.mcp_task_finished"
            assert cli.get("/api/mcp/tasks/nope").status_code == 404
        finally:
            cli.portal.call(c.disconnect)
            mgr._clients.pop("srv", None)
            T._STORE = None
