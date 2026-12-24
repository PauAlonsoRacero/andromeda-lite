"""E3 — panel «Almacenamiento» (§4.26-5/§4.27): tamaño de versiones, puntos fijados y limpieza."""
import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws"))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    from app import create_app
    with TestClient(create_app()) as c:
        yield c


def _vs():
    from app.core.workspace import Workspace, get_workspace_root
    return Workspace(root=get_workspace_root()).versions


def test_storage_vacio(client):
    j = client.get("/api/files/storage").json()
    assert j["checkpoints"] == 0 and j["pinned"] == 0 and j["bytes"] == 0


def test_storage_cuenta_puntos_y_bytes(client):
    vs = _vs()
    cp = vs.begin("c1", "job", "agente")
    vs.write(cp, "a.md", b"x" * 1000)
    vs.write(cp, "a.md", b"y" * 500)
    j = client.get("/api/files/storage").json()
    assert j["checkpoints"] == 1 and j["bytes"] > 0 and j["keep_checkpoints"] >= 1 and j["keep_days"] >= 1


def test_limpiar_respeta_fijados_y_libera(client):
    vs = _vs()
    a = vs.begin("c1", "t1", "viejo")
    vs.write(a, "f.md", b"uno")
    b = vs.begin("c1", "t2", "fijado")
    vs.write(b, "g.md", b"dos")
    vs.pin(b, "importante", True)
    r = client.post("/api/files/storage/clean", json={"keep": 0})
    assert r.status_code == 200
    ids = [c["id"] for c in client.get("/api/files/checkpoints").json()["checkpoints"]]
    assert b in ids and a not in ids
    assert "bytes_freed" in r.json()
