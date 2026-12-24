"""W4: pruebas HTTP (TestClient) de rutas «exentas» de la ronda Maestro Artefactos/CC: /api/art2/design-system*, /api/art2/templates*,
/api/art2/session-report (rechazos) y /api/cc/recipes/{revoke,run-plan}."""
import json

import pytest

from tests.test_agent_loop import _client

P = "proyecto-abc123"


def _art(c, typ="docs", template="informe", title="t"):
    r = c.post("/api/art/", json={"type": typ, "title": title, "template": template})
    assert r.status_code == 200, r.text
    return r.json()


def test_design_system_get_put_conflicto_y_apply(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch) as c:
        g = c.get(f"/api/art2/design-system/{P}").json()
        assert g["revision"] == 0
        ok = c.put(f"/api/art2/design-system/{P}", json={"system": {"tokens": {"--primary": "#e11d48"}}, "revision": 0})
        assert ok.status_code == 200 and ok.json()["revision"] == 1
        assert c.put(f"/api/art2/design-system/{P}", json={"system": {"tokens": {"--primary": "#000000"}}, "revision": 0}).status_code == 409
        assert c.put(f"/api/art2/design-system/{P}", json={"system": {"tokens": {"--primary": "url(http://x)"}}}).status_code == 400
        assert c.get("/api/art2/design-system/..%2Fx").status_code in (400, 404)
        d = _art(c)
        r = c.post(f"/api/art2/design-system/{P}/apply", json={"artifacts": [d["id"], "noexiste"]}).json()
        assert r["tokens"]["--primary"] == "#e11d48"
        by = {x["id"]: x for x in r["results"]}
        assert by[d["id"]]["applied"] is True and by["noexiste"]["applied"] is False       # un fallo no tumba al resto
        assert c.get(f"/api/art/{d['id']}").json()["content"]["theme"]["primary"] == "#e11d48"


def test_design_system_import_css_extrae_y_rechaza(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch) as c:
        r = c.post("/api/art2/design-system/import-css", json={"css": ":root{--primary:#112233;--bg:url(http://evil/x)}"})
        assert r.status_code == 200
        j = r.json()
        assert j["tokens"].get("--primary") == "#112233" and "--bg" not in j["tokens"] and j["rejected"]
        assert c.post("/api/art2/design-system/import-css", json={"css": "x" * 2_000_000}).status_code == 400
        assert c.post("/api/art2/design-system/import-css", json={}).status_code == 400


def test_plantillas_listar_guardar_e_instanciar(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch) as c:
        lst = c.get("/api/art2/templates", params={"type": "docs"}).json()["templates"]
        assert lst and all(t["type"] == "docs" for t in lst)
        content = {"title": "Mía", "blocks": [{"type": "paragraph", "text": "hola"}]}
        s = c.put(f"/api/art2/templates/{P}/mia", json={"type": "docs", "name": "Mía", "description": "d", "content": content})
        assert s.status_code == 200
        assert any(t["id"] == "mia" for t in c.get("/api/art2/templates", params={"type": "docs", "project_id": P}).json()["templates"])
        bad = c.put(f"/api/art2/templates/{P}/mala", json={"type": "docs", "name": "x", "content": {"title": "t", "blocks": [{"type": "script"}]}})
        assert bad.status_code == 400
        a = c.post("/api/art2/templates/instantiate", json={"type": "docs", "template": "mia", "title": "Desde plantilla", "project_id": P})
        assert a.status_code == 200 and a.json()["title"] == "Desde plantilla"
        assert c.post("/api/art2/templates/instantiate", json={"type": "docs", "template": "inexistente", "title": "x"}).status_code in (400, 404)
        assert c.get("/api/art2/templates", params={"type": "nada"}).status_code in (200, 400)


def test_session_report_rechaza_peticiones_invalidas(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch) as c:
        assert c.post("/api/art2/session-report", json={}).status_code in (400, 404, 422)
        assert c.post("/api/art2/session-report", json={"cp": "x", "folder": "nada"}).status_code in (400, 404, 422)


def test_recetas_revoke_y_run_plan_por_http(tmp_path, monkeypatch):
    proy = tmp_path / "p"
    (proy / ".andromeda").mkdir(parents=True)
    (proy / ".andromeda" / "recipes.json").write_text(json.dumps({"recipes": [{"name": "verify", "command": "npm test"}]}), encoding="utf-8")
    with _client(tmp_path, monkeypatch) as c:
        j = c.post("/api/code/folders", json={"path": str(proy)}).json()
        fid = j.get("id") or j["folder"]["id"]
        fp = c.get(f"/api/cc/recipes?folder_id={fid}").json()["recipes"][0]["fingerprint"]
        assert c.post("/api/cc/recipes/revoke", json={"folder_id": fid, "name": "verify"}).json() == {"revoked": False}      # nada que revocar
        assert c.post("/api/cc/recipes/approve", json={"folder_id": fid, "name": "verify", "fingerprint": fp}).status_code == 200
        plan = c.post("/api/cc/recipes/run-plan", json={"folder_id": fid, "name": "verify"}).json()
        assert plan["command"] == "npm test" and plan["background"] is False and "no amplía ningún permiso" in plan["prompt"]
        assert c.post("/api/cc/recipes/revoke", json={"folder_id": fid, "name": "verify"}).json() == {"revoked": True}
        assert c.post("/api/cc/recipes/run-plan", json={"folder_id": fid, "name": "verify"}).status_code == 409            # revocada: ya no se ofrece
        assert c.get(f"/api/cc/recipes?folder_id={fid}").json()["recipes"][0]["status"] == "new"


def test_run_plan_no_esta_en_las_instrucciones_del_agente():
    """Decisión W4 (ver docs): las recetas no se inyectan solas en `agent/instructions.py`; solo por /run y /verify (acción de la persona)."""
    import inspect

    from app.agent import instructions
    assert "run_plan" not in inspect.getsource(instructions) and "recipes" not in inspect.getsource(instructions)
