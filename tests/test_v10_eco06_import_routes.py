"""ECO-06 (API): detectar, previsualizar, importar con confirmación y huella, cancelar el ZIP, revertir. Sesiones de solo lectura."""
import base64
import io
import shutil
import sys
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_v10_eco05_importers import BUENA, _arbol  # noqa: E402


@pytest.fixture()
def cli(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "d"))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "w"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("ANDROMEDA_IMPORT_ALLOWED_DIRS", str(tmp_path))   # cierre 9-dic: el importador solo lee de carpetas permitidas
    (tmp_path / "w").mkdir()
    (tmp_path / "home").mkdir()
    from app import create_app
    app = create_app()
    with TestClient(app, base_url="http://127.0.0.1:8771") as c:
        c.headers.update({"X-Andromeda-Token": app.state.session_token, "Origin": "http://127.0.0.1:8771"})
        c.origen = _arbol(tmp_path / "origen")
        c.tmp = tmp_path
        yield c


def test_flujo_completo_con_carpeta(cli):
    p = cli.post("/api/imports/preview", json={"path": str(cli.origen)}).json()
    assert p["counts"]["quarantine"] == 1 and p["counts"]["safe"] >= 4
    # sin confirmación expresa o con huella vieja no se importa
    assert cli.post("/api/imports/apply", json={"path": str(cli.origen), "fingerprint": p["fingerprint"]}).status_code == 400
    assert cli.post("/api/imports/apply", json={"path": str(cli.origen), "fingerprint": "x" * 64, "confirm": True}).status_code == 409
    r = cli.post("/api/imports/apply", json={"path": str(cli.origen), "fingerprint": p["fingerprint"], "confirm": True, "activate": True})
    assert r.status_code == 200, r.text
    res = r.json()
    assert res["activated"] is True and res["plugin_id"].startswith("imp-") and res["skills_loaded"] >= 0
    assert [i["plugin_id"] for i in cli.get("/api/imports").json()["imports"]] == [res["plugin_id"]]
    plug = {x["id"]: x for x in cli.get("/api/plugins").json()["plugins"]}
    assert res["plugin_id"] in plug
    ses = cli.get("/api/imports/sessions").json()["sessions"]
    assert len(ses) == 1 and ses[0]["readonly"] is True
    s = cli.get(f"/api/imports/sessions/{ses[0]['id']}").json()
    assert s["readonly"] is True and "allowed_tools" not in s
    rv = cli.post(f"/api/imports/{res['import_id']}/revert")
    assert rv.status_code == 200 and rv.json()["ok"] is True
    assert cli.get("/api/imports").json()["imports"] == [] and cli.get("/api/imports/sessions").json()["sessions"] == []
    assert cli.post(f"/api/imports/{res['import_id']}/revert").status_code == 404


def test_zip_subir_previsualizar_cancelar_e_importar(cli):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("paquete/.claude/skills/resumen-notas/SKILL.md", BUENA)
    z64 = base64.b64encode(b.getvalue()).decode()
    up = cli.post("/api/imports/zip", json={"zip_base64": z64}).json()
    zid = up["zip_id"]
    assert up["preview"]["counts"]["safe"] == 1
    assert cli.delete(f"/api/imports/zip/{zid}").json()["success"] is True                 # cancelar no deja rastro
    assert cli.post("/api/imports/preview", json={"zip_id": zid}).status_code == 404
    up = cli.post("/api/imports/zip", json={"zip_base64": z64}).json()
    r = cli.post("/api/imports/apply", json={"zip_id": up["zip_id"], "fingerprint": up["preview"]["fingerprint"], "confirm": True})
    assert r.status_code == 200 and r.json()["activated"] is False                         # por defecto nada se activa
    assert not (cli.tmp / "d" / "imports_tmp" / up["zip_id"]).exists()


def test_rutas_malas(cli):
    assert cli.post("/api/imports/preview", json={}).status_code == 400
    assert cli.post("/api/imports/preview", json={"path": "relativa/x"}).status_code == 400
    assert cli.post("/api/imports/preview", json={"path": "/no/existe/nunca"}).status_code == 400
    assert cli.post("/api/imports/zip", json={"zip_base64": base64.b64encode(b"no zip").decode()}).status_code == 400
    assert cli.post("/api/imports/zip", json={}).status_code == 400
    assert cli.get("/api/imports/sessions/..%2Fx").status_code in (404, 422)


def test_detectar_sitios_habituales(cli):
    c = Path.home() / ".claude" / "skills" / "resumen-notas"        # el conftest aísla Path.home()
    c.mkdir(parents=True)
    (c / "SKILL.md").write_text(BUENA, encoding="utf-8")
    cands = cli.get("/api/imports/detect").json()["candidates"]
    try:
        assert any(x["path"].endswith(".claude") and x["counts"]["safe"] == 1 for x in cands), cands
    finally:
        shutil.rmtree(Path.home() / ".claude", ignore_errors=True)
