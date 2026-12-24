"""NEW-47 — consola única de agentes: tres tareas en paralelo se distinguen; aprobar desde la consola usa el mismo flujo con la huella
exacta y no cambia el alcance; sin datos de coste, «desconocido»; los avisos no llevan contenido sensible y se pueden silenciar."""
import asyncio
import json
from types import SimpleNamespace

import pytest

from app.agent import console
from app.agent.jobs import JobManager
from app.agent.loop import AgentResult

SECRETO = "contraseña-super-secreta"


def _req(rid):
    return SimpleNamespace(id=rid, extra={})


async def _tres(jm: JobManager):
    """Una espera aprobación (con argumentos sensibles), otra falla, otra corre."""
    decision = {}
    empezadas = asyncio.Event()

    async def espera(job):
        args = {"path": "notas.txt", "content": SECRETO}
        job.meta["task"] = f"escribir {SECRETO}"
        job.events.append({"type": "usage", "prompt_eval_count": 100, "eval_count": 20})
        job.events.append({"type": "approval", "id": "r1", "name": "write_file", "args": args, "preview": "escribir notas.txt"})
        req = _req("r1")
        decision["ok"] = await job.approver(req)
        decision["scope"] = req.extra.get("scope")
        return AgentResult(text="ok", rounds=1)

    async def falla(job):
        job.meta["task"] = "falla"
        raise RuntimeError("boom")

    async def corre(job):
        job.meta["task"] = "larga"
        empezadas.set()
        await asyncio.sleep(30)
        return AgentResult(text="", rounds=1)

    j1, j2, j3 = jm.start(espera), jm.start(falla), jm.start(corre)
    await empezadas.wait()
    for _ in range(20):
        await asyncio.sleep(0)
    return j1, j2, j3, decision


def test_tres_tareas_en_paralelo_se_distinguen_y_sin_coste_es_desconocido():
    async def escenario():
        jm = JobManager()
        j1, j2, j3, _ = await _tres(jm)
        v = console.build(jm)
        j3.task.cancel()
        return v, (j1.id, j2.id, j3.id)

    v, (a, b, c) = asyncio.run(escenario())
    por_id = {i["id"]: i for i in v["items"]}
    assert por_id[a]["bucket"] == "needs_approval" and por_id[b]["bucket"] == "failed" and por_id[c]["bucket"] == "running"
    assert [i["bucket"] for i in v["items"]] == ["needs_approval", "failed", "running"]          # ordenado por atención
    assert v["counts"] == {"needs_approval": 1, "failed": 1, "running": 1, "done": 0}
    assert por_id[a]["tokens"] == {"value": 120, "source": "measured"}
    assert por_id[c]["tokens"] == {"value": None, "source": "unknown"}
    assert all(i["cost"] == {"value": None, "currency": None, "source": "unknown"} for i in v["items"])
    assert por_id[b]["elapsed_s"]["source"] == "measured" and por_id[b]["elapsed_s"]["final"] is True
    assert por_id[c]["elapsed_s"]["final"] is False
    assert por_id[a]["trace"] == f"/api/agent/jobs/{a}"
    # avisos: prioridad y nada sensible
    kinds = {n["job"]: (n["kind"], n["priority"]) for n in v["notifications"]}
    assert kinds == {a: ("needs_approval", "high"), b: ("failed", "normal")}
    assert SECRETO not in json.dumps(v["notifications"]) and "boom" not in json.dumps(v["notifications"])


def test_aprobar_con_huella_exacta_y_alcance_una_vez():
    async def escenario():
        jm = JobManager()
        j1, j2, j3, decision = await _tres(jm)
        p = console.build(jm)["items"][0]["pending"][0]
        assert p["fingerprint"] == console.fingerprint("write_file", {"path": "notas.txt", "content": SECRETO})
        otra = console.fingerprint("write_file", {"path": "otro.txt", "content": SECRETO})
        r_mala = console.approve(jm, j1.id, "r1", True, otra)                  # argumento distinto: no se aprueba
        r_vacia = console.approve(jm, j1.id, "r1", True, "")
        sigue = j1.status
        r_ok = console.approve(jm, j1.id, "r1", True, p["fingerprint"])
        await asyncio.sleep(0.01)
        r_otra_vez = console.approve(jm, j1.id, "r1", True, p["fingerprint"])
        j3.task.cancel()
        return r_mala, r_vacia, sigue, r_ok, r_otra_vez, decision, j1.status

    r_mala, r_vacia, sigue, r_ok, r_otra_vez, decision, st = asyncio.run(escenario())
    assert (r_mala, r_vacia, sigue) == ("fingerprint", "fingerprint", "waiting_approval")
    assert r_ok == "ok" and decision == {"ok": True, "scope": "once"} and st == "done"
    assert r_otra_vez == "not_found"


def test_silenciar_avisos(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))

    async def escenario():
        jm = JobManager()
        j1, j2, j3, _ = await _tres(jm)
        console.set_mute(job=j2.id, muted=True)
        v1 = console.build(jm, console.load_mute())
        console.set_mute(all_=True)
        v2 = console.build(jm, console.load_mute())
        j3.task.cancel()
        return v1, v2, j1.id

    v1, v2, a = asyncio.run(escenario())
    assert [n["job"] for n in v1["notifications"]] == [a]
    assert v2["notifications"] == [] and v2["counts"]["needs_approval"] == 1           # silenciar no oculta la consola


def test_rutas_http_de_la_consola(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app import create_app
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    app = create_app()
    with TestClient(app) as c:
        jm = JobManager()
        app.state.agent_jobs = jm
        j1, j2, j3, decision = c.portal.call(_tres, jm)
        v = c.get("/api/agent/console").json()
        assert v["counts"] == {"needs_approval": 1, "failed": 1, "running": 1, "done": 0}
        fp = v["items"][0]["pending"][0]["fingerprint"]
        r = c.post("/api/agent/console/approve", json={"job_id": j1.id, "id": "r1", "allow": True, "fingerprint": "0" * 64})
        assert r.status_code == 409 and r.json()["error_key"] == "err.console_fingerprint"
        r = c.post("/api/agent/console/approve", json={"job_id": j1.id, "id": "r1", "allow": False, "fingerprint": fp})
        assert r.status_code == 200 and r.json()["scope"] == "once"
        assert c.post("/api/agent/console/approve", json={"job_id": "nope", "id": "r1", "fingerprint": fp}).status_code == 404
        assert c.put("/api/agent/console/mute", json={"all": True}).json()["muted"]["all"] is True
        assert c.put("/api/agent/console/mute", json={"all": "si"}).status_code == 400
        assert c.get("/api/agent/console").json()["notifications"] == []
        c.portal.call(jm.shutdown)
    assert decision["ok"] is False
