"""Rutas /api/coordinator (PMN-011..015) con FastAPI TestClient y dobles (sin modelo ni Ollama)."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.agent.mas_tasks import TaskRepository
from app.core.coordinator.coordinator import Coordinator
from app.core.coordinator.store import CoordinatorStore
from app.core.runs.store import RunStore
from app.routes import coordinator as rt

PID = "proj-0001-abcdef"


@pytest.fixture
def cli(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    from app.core import project_store as ps
    from app.core import projects as pj
    pj.project_root(PID, create=True); ps.create({"id": PID, "name": "P"})
    app = FastAPI(); app.include_router(rt.router)
    app.state.run_store = RunStore(tmp_path / "r.db")
    app.state.coordinator = Coordinator(CoordinatorStore(tmp_path / "c.db"), TaskRepository(tmp_path / "t.db"), app.state.run_store,
                                        snapshot_fn=lambda p: {"hash": "h", "security_fingerprint": "s", "sections": []}, data_dir=tmp_path)
    return TestClient(app)


def test_flujo_http_completo(cli):
    assert cli.post(f"/api/coordinator/{PID}/message", json={"text": "crea el informe A del trimestre"}).status_code == 409   # opt-in
    cli.post(f"/api/coordinator/{PID}/enable", json={"enabled": True, "goal": "Informe"})
    r = cli.post(f"/api/coordinator/{PID}/message", json={"text": "Crea el informe A del trimestre"}).json()
    tid = r["task_id"]
    assert cli.post(f"/api/coordinator/{PID}/dispatch").json()["claim"] is None            # propuesta sin aceptar: nada corre
    assert cli.post(f"/api/coordinator/tasks/{tid}/accept-proposal", json={"owned": ["docs"]}).status_code == 200
    claim = cli.post(f"/api/coordinator/{PID}/dispatch").json()["claim"]
    assert claim["task_id"] == tid
    b = cli.get(f"/api/coordinator/{PID}/board").json()
    assert b["counts"]["working"] == 1 and b["total"] == 1 and b["generation_slot"]["max_active"] == 1
    assert cli.post(f"/api/coordinator/tasks/{tid}/accept-result").status_code == 400          # nada que aceptar aún
    ch = cli.post(f"/api/coordinator/tasks/{tid}/changes", json={"rel": "docs/a.md", "new_text": "hola\n"}).json()
    assert cli.post(f"/api/coordinator/changes/{ch['id']}/apply", json={}).json()["applied"] is True
    assert cli.get(f"/api/coordinator/tasks/{tid}/changes").json()["changes"][0]["status"] == "applied"
    assert cli.get(f"/api/coordinator/tasks/{tid}/context").json()["stale"] is False
    assert cli.post("/api/coordinator/suspend").json()["suspended"]
    assert cli.post("/api/coordinator/resume").json()["resumed"]
    assert cli.post(f"/api/coordinator/tasks/{tid}/nope").status_code == 404
