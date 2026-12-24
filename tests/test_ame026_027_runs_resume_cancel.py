"""AME-026 (checkpoint sin secretos, sin run en incógnito) y AME-027 (cancelar llega al ejecutor; ajeno = 404)."""
import asyncio
import json
import types

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.agent import resume_approval as rap
from app.core.runs.store import RunStore
from app.routes import runs as runs_route

CANARIO_SK = "sk-CANARIOSINTETICO1234567890abcd"
CANARIO_PW = "password: hunter2-canario"


def _store(tmp_path):
    return RunStore(tmp_path / "runs.db")


def test_remember_redacta_secretos_en_checkpoint(tmp_path):
    s = _store(tmp_path)
    body = {"messages": [{"role": "user", "content": f"usa {CANARIO_SK} y {CANARIO_PW}"}], "model": "m", "project_id": "p1"}
    assert rap.remember(s, "r1", body, incognito=False)
    crudo = json.dumps(s.last_checkpoint("r1"))
    assert CANARIO_SK not in crudo and "hunter2-canario" not in crudo
    assert "[REDACTADO]" in crudo


def test_remember_incognito_no_crea_run_ni_checkpoint(tmp_path):
    s = _store(tmp_path)
    assert rap.remember(s, "r2", {"messages": [], "model": "m"}, incognito=True) is False
    assert s.get("r2") is None and s.last_checkpoint("r2") is None
    assert rap.effect_sink(s, "r2", incognito=True) is None


def test_efecto_guarda_huella_no_argumentos(tmp_path):
    s = _store(tmp_path)
    s.start("r3", project_id=None, kind="agent")
    rap.effect_sink(s, "r3")("write_file", {"path": "x", "content": CANARIO_SK})
    assert CANARIO_SK not in json.dumps(s.last_checkpoint("r3"))
    assert s.last_checkpoint("r3")["effects_done"][0]["tool"] == "write_file"


class _FakeJM:
    def __init__(self):
        self.jobs, self.cancelled = {}, []

    def get(self, i):
        return self.jobs.get(i)

    def cancel(self, i):
        self.cancelled.append(i)
        return True


def _app(tmp_path):
    app = FastAPI()
    app.include_router(runs_route.router)
    app.state.run_store = _store(tmp_path)
    app.state.agent_jobs = _FakeJM()
    return app


def test_cancel_llega_al_ejecutor_vivo_y_queda_cancelling(tmp_path):
    app = _app(tmp_path)
    app.state.run_store.start("a", project_id="p1", kind="agent")
    app.state.agent_jobs.jobs["a"] = types.SimpleNamespace(status="running")
    c = TestClient(app)
    r = c.post("/api/runs/a/cancel?project_id=p1").json()
    assert r["state"] == "cancelling" and app.state.agent_jobs.cancelled == ["a"]
    run = c.get("/api/runs/a?project_id=p1").json()["run"]
    assert run["status"] == "running" and run["state"] == "cancelling"      # no `cancelled` hasta que el ejecutor confirma
    app.state.run_store.finish_run("a", "cancelled")
    assert c.get("/api/runs/a").json()["run"]["status"] == "cancelled"


def test_cancel_sin_ejecutor_vivo_cierra_el_run(tmp_path):
    app = _app(tmp_path)
    app.state.run_store.start("b", project_id=None, kind="agent")
    r = TestClient(app).post("/api/runs/b/cancel").json()
    assert r["state"] == "cancelled" and app.state.run_store.get("b")["status"] == "cancelled"


def test_run_ajeno_o_inexistente_404_indistinguible(tmp_path):
    app = _app(tmp_path)
    app.state.run_store.start("x", project_id="otro", kind="agent")
    app.state.agent_jobs.jobs["x"] = types.SimpleNamespace(status="running")
    c = TestClient(app)
    ajeno = c.post("/api/runs/x/cancel?project_id=mio")
    nada = c.post("/api/runs/zzz/cancel?project_id=mio")
    assert ajeno.status_code == nada.status_code == 404 and ajeno.json() == nada.json()
    assert app.state.agent_jobs.cancelled == []
    for url in ("/api/runs/x/messages?project_id=mio",):
        assert c.get(url).status_code == 404
    assert c.post("/api/runs/x/messages?project_id=mio", json={"kind": "note", "text": "hola"}).status_code == 404
    assert c.delete("/api/runs/x/messages/m1?project_id=mio").status_code == 404
    assert c.get("/api/runs/x?project_id=mio").status_code == 404
    assert c.get("/api/runs/x/trace?project_id=mio").status_code == 404
