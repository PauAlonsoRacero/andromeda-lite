"""E1 — endpoint que alimenta el panel lateral «Progreso / Salidas / Usado»."""
import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    from app import create_app
    with TestClient(create_app()) as c:
        yield c


def test_session_vacia(client):
    r = client.get("/api/agent/session", params={"conv": "nueva"})
    assert r.status_code == 200
    j = r.json()
    assert j["plan"] == [] and j["outputs"] == []
    assert j["progress"] == {"done": 0, "total": 0, "current": None}


def test_session_devuelve_plan_y_progreso(client, tmp_path):
    from app.agent.plan import PlanStore
    PlanStore(tmp_path / "plans").set("c1", [
        {"text": "Leer", "status": "done"}, {"text": "Escribir", "status": "in_progress"},
        {"text": "Probar", "status": "pending"}])
    j = client.get("/api/agent/session", params={"conv": "c1"}).json()
    assert [i["text"] for i in j["plan"]] == ["Leer", "Escribir", "Probar"]
    assert j["progress"] == {"done": 1, "total": 3, "current": 2}


def test_session_lista_archivos_cambiados_por_punto_de_control(client):
    from app.core.workspace import get_workspace_root
    from app.core.workspace import Workspace
    vs = Workspace(root=get_workspace_root()).versions
    cp = vs.begin("c2", "job", "agente")
    vs.write(cp, "informe.md", b"# hola")
    j = client.get("/api/agent/session", params={"conv": "c2"}).json()
    assert j["outputs"][0]["checkpoint"] == cp
    assert j["outputs"][0]["files"][0]["path"] == "informe.md"
    assert j["outputs"][0]["files"][0]["op"] == "create"
    assert get_workspace_root() is not None


def test_session_incognito_no_lee_plan_de_disco(client, tmp_path):
    from app.agent.plan import PlanStore
    PlanStore(tmp_path / "plans").set("c3", [{"text": "x", "status": "pending"}])
    j = client.get("/api/agent/session", params={"conv": "c3", "incognito": "true"}).json()
    assert j["plan"] == []


def test_chat_expone_memories_used_en_el_meta():
    """El panel «Usado en esta sesión» necesita saber si se leyó memoria; antes solo llegaba rag_sources."""
    import re
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent / "backend/app/routes/chat.py").read_text(encoding="utf-8")
    assert re.search(r'meta\["memories_used"\]\s*=\s*_memories_used', src)


def test_version_draft_scoped(client):
    from app.core.workspace import Workspace, get_workspace_root
    ws = Workspace(root=get_workspace_root())
    vs = ws.versions
    cp = vs.begin("hilo", "job", "agente")
    vs.write(cp, "uno.md", b"primero")
    vs.write(cp, "dos.md", b"segundo")
    vs.write(cp, "uno.md", b"ultimo")
    url = "/api/files/versions/draft"
    args = {"path": "uno.md", "conv": "hilo"}
    versions = client.get(url, params=args).json()["versions"]
    assert len(versions) == 2, vs.history("uno.md")
    args["change"] = versions[-1]["id"]
    assert client.get(url, params=args).json() == {"draft": "primero"}
    for other in ({"conv": "otro"}, {"path": "dos.md"}, {"path": "../fuera"}):
        assert client.get(url, params={**args, **other}).status_code == 400
    assert (ws.root / "uno.md").read_bytes() == b"ultimo"
