"""CC-10 · consola de agentes: estados de la vista de agentes, filtros s:/a:/n:/o:, agrupar, peek, responder, --json."""
import asyncio
import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.agent import console
from app.agent.jobs import JobManager
from app.agent.loop import AgentResult

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "cli"))
import andromeda_cli as cli  # noqa: E402


def _req(rid):
    return SimpleNamespace(id=rid, extra={})


async def _escena(jm):
    ev_start = asyncio.Event()

    async def espera(job):
        job.meta.update({"task": "pregunta sensible", "conv": "code:fA"})
        job.events.append({"type": "assistant", "text": "¿escribo notas.txt?", "round": 1})
        job.events.append({"type": "tool", "name": "read_file", "ok": True})
        job.events.append({"type": "approval", "id": "r1", "name": "write_file", "args": {"path": "n.txt"}, "preview": "escribir n.txt"})
        await job.approver(_req("r1"))
        return AgentResult(text="ok", rounds=1)

    async def falla(job):
        job.meta.update({"task": "rompe", "conv": "chat1"})
        raise RuntimeError("boom")

    async def corre(job):
        job.meta.update({"task": "larga", "conv": "code:fA"})
        ev_start.set()
        await asyncio.sleep(30)
        return AgentResult(text="", rounds=1)

    async def acaba(job):
        job.meta.update({"task": "hecha", "conv": "chat1"})
        return AgentResult(text="ok", rounds=1)

    js = [jm.start(espera), jm.start(falla), jm.start(corre), jm.start(acaba)]
    await ev_start.wait()
    for _ in range(30):
        await asyncio.sleep(0)
    return js


def test_state_of_cubre_el_vocabulario():
    assert console.state_of("running") == "working" and console.state_of("running", idle=True) == "idle"
    assert console.state_of("waiting_approval") == "needs_input" and console.state_of("running", pending=1) == "needs_input"
    assert console.state_of("done") == "completed" and console.state_of("error") == "failed"
    assert console.state_of("cancelled") == "stopped" and console.state_of("interrupted") == "stopped"


def test_reposo_por_inactividad_medida():
    job = SimpleNamespace(id="zz", events=[{"type": "x"}])
    assert console._idle(job, 1000.0) is False
    assert console._idle(job, 1000.0 + console.IDLE_S + 1) is True
    job.events.append({"type": "y"})
    assert console._idle(job, 1000.0 + console.IDLE_S + 2) is False


def test_parse_y_filtros():
    f = console.parse_query("s:blocked n:rom o:chat1 a:si hola")
    assert f["s"] == ["needs_input"] and f["n"] == ["rom"] and f["o"] == ["chat1"] and f["a"] is True and f["free"] == ["hola"]


def test_vista_filtrada_agrupada_peek_y_respuesta(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))

    async def esc():
        jm = JobManager()
        j1, j2, j3, j4 = await _escena(jm)
        v = console.build(jm, {})
        by = {i["id"]: i["state"] for i in v["items"]}
        assert by == {j1.id: "needs_input", j2.id: "failed", j3.id: "working", j4.id: "completed"}
        assert v["states"]["needs_input"] == 1 and v["counts"]["needs_approval"] == 1
        assert [i["id"] for i in console.build(jm, {}, query="s:needs_input")["items"]] == [j1.id]
        assert {i["id"] for i in console.build(jm, {}, query="o:code:fa")["items"]} == {j1.id, j3.id}
        assert [i["id"] for i in console.build(jm, {}, query="a:si n:rompe")["items"]] == [j2.id]
        g = console.build(jm, {}, group="origin")["groups"]
        assert {x["origin"]: x["count"] for x in g} == {"code:fA": 2, "chat1": 2} and g[0]["origin"] == "code:fA"   # el que pide atención, primero
        p = console.peek(jm, j1.id)
        assert p["state"] == "needs_input" and p["last_text"] == "¿escribo notas.txt?" and p["recent_tools"] == [{"name": "read_file", "ok": True}]
        assert p["pending"][0]["fingerprint"] and p["can_reply"]
        assert console.peek(jm, "nope") is None
        # responder en texto: entra como add_context y NO aprueba (la aprobación sigue pendiente)
        assert console.reply(jm, j3.id, "usa pytest -q") == "ok"
        from app.core.runs.mailbox_registry import mailbox_for
        q = mailbox_for(j3.id).pending()
        assert q and q[0]["kind"] == "add_context" and "pytest" in q[0]["text"]
        assert console.reply(jm, j1.id, "sí, apruébalo") == "ok" and j1.pending                   # el texto no aprueba nada
        assert console.reply(jm, j4.id, "x") == "not_active" and console.reply(jm, j3.id, " ") == "empty"
        assert console.reply(jm, j3.id, "x" * 3000) == "too_long" and console.reply(jm, "nope", "x") == "not_found"
        # aprobar con la huella sigue siendo la vía de aprobación
        assert console.approve(jm, j1.id, "r1", True, p["pending"][0]["fingerprint"]) == "ok"
        jm.shutdown()
        return jm
    asyncio.run(esc())


def test_incognito_el_peek_solo_da_metadatos(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))

    async def esc():
        jm = JobManager()
        started = asyncio.Event()

        async def f(job):
            job.meta.update({"task": "secreto", "incognito": True})
            job.events.append({"type": "assistant", "text": "dato privado"})
            started.set()
            await asyncio.sleep(10)
            return AgentResult(text="", rounds=1)
        j = jm.start(f)
        await started.wait()
        p = console.peek(jm, j.id)
        assert p["incognito"] and p["last_text"] == ""
        jm.shutdown()
    asyncio.run(esc())


def test_rutas_http_y_cli_json(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app import create_app
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    app = create_app()
    with TestClient(app) as c:
        jm = JobManager()
        app.state.agent_jobs = jm
        j1, j2, j3, j4 = c.portal.call(_escena, jm)
        v = c.get("/api/agent/console", params={"q": "s:failed"}).json()
        assert [i["id"] for i in v["items"]] == [j2.id] and v["query"] == "s:failed"
        assert c.get("/api/agent/console", params={"group": "origin"}).json()["groups"]
        p = c.get(f"/api/agent/console/{j1.id}/peek").json()
        assert p["state"] == "needs_input"
        assert c.get("/api/agent/console/nope/peek").status_code == 404
        r = c.post(f"/api/agent/console/{j3.id}/reply", json={"text": "hola"}).json()
        assert r == {"success": True, "applies": "next_safe_point", "grants_permissions": False}
        assert c.post(f"/api/agent/console/{j4.id}/reply", json={"text": "hola"}).status_code == 409
        assert c.post(f"/api/agent/console/{j3.id}/reply", json={"text": ""}).status_code == 400
        # CLI --json con el mismo contenido que la vista
        snap = c.get("/api/agent/console", params={"q": "s:needs_input"}).json()
        out = io.StringIO()
        rc = cli.cmd_agents(["s:needs_input", "--json"], get=lambda url, t=0: snap if "q=s%3Aneeds_input" in url else {"error": url}, out=out)
        assert rc == 0 and json.loads(out.getvalue())["items"][0]["id"] == j1.id
        c.portal.call(jm.shutdown)


def test_cli_texto_y_error():
    snap = {"items": [{"id": "abcdef123456", "state": "working", "origin": "chat1", "title": "tarea"}], "states": {"working": 1}}
    out = io.StringIO()
    assert cli.cmd_agents([], get=lambda url, t=0: snap, out=out) == 0 and "working" in out.getvalue() and "abcdef12" in out.getvalue()
    assert cli.cmd_agents([], get=lambda url, t=0: {"error": "sin backend"}, out=io.StringIO()) == 1
