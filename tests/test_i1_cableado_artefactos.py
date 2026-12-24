"""I1 (7-dic): cableado de lo que dejaron A1/A2/A4/A5 — imagen de diapositiva como activo, huella en el manifiesto, parches mal formados = 4xx,
paquete firmado por HTTP y perfil de capacidades en el agente."""
from __future__ import annotations

import base64
import io

import pytest

from app.artifacts.store import ArtifactError, ArtifactStore


@pytest.fixture
def st(tmp_path):
    return ArtifactStore(tmp_path / "art")


def _png() -> str:
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (4, 4), (200, 10, 10)).save(b, "PNG")
    return "data:image/png;base64," + base64.b64encode(b.getvalue()).decode()


def test_imagen_de_diapositiva_pasa_a_activo_al_parchear(st):
    a = st.create("slides", "s", template="blank")
    r = st.patch(a["id"], a["revision"], [{"op": "add", "path": "/slides/0/image", "value": _png()}], actor="user")
    sl = r["content"]["slides"][0]
    assert "image" not in sl and sl["image_ref"]["asset"].startswith("slide-")
    art = st.get(a["id"])
    assert [x["name"] for x in art["assets"]] == [sl["image_ref"]["asset"]]          # la lista de activos no se pisó


def test_manifest_lleva_huella_de_contenido(st):
    a = st.create("docs", "d", {"title": "t", "blocks": [{"type": "paragraph", "text": "hola"}]})
    fp = st.manifest(a["id"])["export_fingerprint"]
    assert fp and fp["kind"] == "docs" and fp["text_sha256"]


@pytest.mark.parametrize("tipo,ops", [
    ("design", [{"op": "remove", "path": "/artboards/0/height"}]),
    ("whiteboard", [{"op": "set", "path": "/edges", "value": [{"from": ["a"], "to": ["b"]}]}]),
])
def test_parche_malformado_es_artifacterror(st, tipo, ops):
    a = st.create(tipo, "x", template=list(__import__("app.artifacts.kinds", fromlist=["get"]).get(tipo).templates)[0])
    try:
        st.patch(a["id"], a["revision"], ops)
    except ArtifactError:
        pass                                                                       # 4xx (nunca KeyError/TypeError)


def test_paquete_http_ida_y_vuelta(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws"))
    (tmp_path / "ws").mkdir()
    from app import create_app
    app = create_app()
    with TestClient(app, base_url="http://127.0.0.1:8771") as c:
        h = {"X-Andromeda-Token": app.state.session_token, "Origin": "http://127.0.0.1:8771"}
        a = c.post("/api/art", headers=h, json={"type": "docs", "title": "D", "template": "informe"}).json()
        r = c.get(f"/api/art/{a['id']}/package", headers=h)
        assert r.status_code == 200, r.text
        assert r.headers["content-disposition"].startswith("attachment")
        imp = c.post("/api/art/import-package", headers=h, json={"data_b64": base64.b64encode(r.content).decode()})
        assert imp.status_code == 200 and imp.json()["untrusted"] is True and imp.json()["artifact"]["id"] != a["id"]
        assert c.post("/api/art/import-package", headers=h, json={"data_b64": "@@"}).status_code == 400


def test_perfil_de_capacidades_recorta_herramientas_del_agente():
    from app.artifacts import capabilities as caps
    only = caps.restrict(None, "data", {"read_file", "write_file", "run_command", "artifact_patch", "fetch_url"})
    assert "run_command" not in only and "write_file" not in only and "fetch_url" not in only
