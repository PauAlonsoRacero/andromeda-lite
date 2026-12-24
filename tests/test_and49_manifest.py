"""AND-49: manifest verificable (ID, MIME, hash del contenido, productor, workspace) y «descarga == hash»."""
import base64
import hashlib
import json

from app.artifacts.store import ArtifactStore

DOC = {"title": "Informe", "blocks": [{"type": "paragraph", "text": "texto"}]}


def test_manifest_campos_y_hash_estable(tmp_path):
    st = ArtifactStore(tmp_path / "art")
    a = st.create("docs", "d", DOC, actor="agent")
    m = st.manifest(a["id"], "/ruta/secreta/ws")
    assert {"id", "mime", "sha256", "producer", "workspace", "size", "revision", "type"} <= set(m)
    assert m["producer"] == "agent" and m["mime"] == "application/json"
    assert m["sha256"] == ArtifactStore.content_hash(a["content"])
    assert "secreta" not in json.dumps(m) and len(m["workspace"]) == 12      # id opaco, no la ruta
    b = st.patch(a["id"], 1, [{"op": "set", "path": "/blocks/0/text", "value": "otro"}], actor="user")
    m2 = st.manifest(a["id"], "/ruta/secreta/ws")
    assert m2["sha256"] != m["sha256"] and m2["producer"] == "user" and m2["revision"] == b["revision"]
    assert m2["workspace"] == m["workspace"]


def test_manifest_asset_detecta_manipulacion(tmp_path):
    st = ArtifactStore(tmp_path / "art")
    a = st.create("docs", "d", DOC)
    st.add_asset(a["id"], "a.png", b"\x89PNGdatos")
    assert st.manifest(a["id"])["assets"][0]["verified"] is True
    st.asset_path(a["id"], "a.png").write_bytes(b"manipulado")
    assert st.manifest(a["id"])["assets"][0]["verified"] is False


def test_http_descarga_igual_al_hash(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws"))
    (tmp_path / "ws").mkdir()
    from app import create_app
    app = create_app()
    with TestClient(app, base_url="http://127.0.0.1:8773") as c:
        h = {"X-Andromeda-Token": app.state.session_token, "Origin": "http://127.0.0.1:8773"}
        aid = c.post("/api/art", headers=h, json={"type": "docs", "title": "D", "template": "informe"}).json()["id"]
        raw = b"\x89PNG-bytes"
        assert c.put(f"/api/art/{aid}/assets/a.png", headers=h, json={"data": base64.b64encode(raw).decode()}).status_code == 200
        man = c.get(f"/api/art/{aid}/manifest", headers=h).json()
        assert man["assets"][0]["sha256"] == hashlib.sha256(raw).hexdigest()
        r = c.get(f"/api/art/{aid}/assets/a.png", headers=h)
        assert r.status_code == 200 and hashlib.sha256(r.content).hexdigest() == r.headers["x-content-sha256"] == man["assets"][0]["sha256"]
        for fmt in ("json", "html"):
            e = c.get(f"/api/art/{aid}/export", headers=h, params={"fmt": fmt})
            assert e.status_code == 200 and hashlib.sha256(e.content).hexdigest() == e.headers["x-content-sha256"]
        # manipulación en disco: el asset deja de servirse
        (tmp_path / "datos" / "artifacts" / aid / "assets" / "a.png").write_bytes(b"otro")
        assert c.get(f"/api/art/{aid}/assets/a.png", headers=h).status_code == 409
        assert c.get("/api/art/zzzzzzzzzzzz/manifest", headers=h).status_code == 404
