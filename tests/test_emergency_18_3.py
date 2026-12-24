"""18.3 — «detener todo»: cancela tareas, cierra MCP, deja rastro de auditoría; sin red."""
import asyncio

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.agent.jobs import JobManager
from app.observability.audit_chain import AuditChain
from app.routes import emergency


class FakeMCP:
    closed = 0

    async def disconnect_all(self):
        FakeMCP.closed += 2
        return 2


def test_para_todo_y_audita(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    app = FastAPI(); app.include_router(emergency.router)
    jm = JobManager()

    async def lento(job):
        while not job.cancel.is_set():
            await asyncio.sleep(0.01)
        return None
    holder = {}

    async def main():
        holder["j1"] = jm.start(lento); holder["j2"] = jm.start(lento)
        await asyncio.sleep(0.05)
        app.state.agent_jobs = jm; app.state.mcp_manager = FakeMCP()
        n = jm.cancel_all()
        await asyncio.sleep(0.1)
        return n
    assert asyncio.run(main()) == 2 and holder["j1"].cancel.is_set() and holder["j2"].cancel.is_set()


def test_ruta(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    app = FastAPI(); app.include_router(emergency.router)
    app.state.agent_jobs = JobManager(); app.state.mcp_manager = FakeMCP()
    r = TestClient(app).post("/api/emergency/stop").json()
    assert r["ok"] and r["mcp_closed"] == 2 and r["audited"] is True
    assert AuditChain(tmp_path).verify()["ok"] is True


def test_sin_gestores_no_falla(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    app = FastAPI(); app.include_router(emergency.router)
    assert TestClient(app).post("/api/emergency/stop").json()["jobs_cancelled"] == 0
