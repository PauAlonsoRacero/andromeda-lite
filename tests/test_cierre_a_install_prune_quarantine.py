"""Cierre 9-dic · (5) rutas HTTP sin test hasta ahora: POST /api/install/prune y DELETE /api/install/quarantine/{qid}."""
import base64
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core import install_manifest as im
from app.core import install_quarantine as iq
from app.core import paths


def b64(s):
    return base64.b64encode(s.encode()).decode()


@pytest.fixture
def client(tmp_path, monkeypatch):
    from app.routes import ad4_install as ri
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setenv(paths.ENV_VAR, str(data))
    app = FastAPI()
    app.state.plugins_dir = tmp_path / "plugins"
    app.state.settings = SimpleNamespace(memory_db_path=str(data / "memory.db"))
    app.state.install_trust = {"builtin_ids": [], "verified": {}}
    app.include_router(ri.router)
    return TestClient(app), data


def _instalar(c, cid, *, auto=False, depends=()):
    comp = {"kind": "skill", "id": cid, "source": f"local:{cid}", "version": "1.0.0", "trust": "local",
            "files": [{"path": f"skills/{cid}/SKILL.md", "content_b64": b64(f"{cid}\n")}]}
    if auto:
        comp["auto"] = True
    if depends:
        comp["depends"] = list(depends)
    p = c.post("/api/install/plan", json={"components": [comp], "scope": "user"})
    assert p.status_code == 200, p.text
    p = p.json()
    assert c.post(f"/api/install/plan/{p['id']}/approve", json={"fingerprint": p["fingerprint"], "nonce": p["nonce"], "confirm": True}).status_code == 200
    r = c.post(f"/api/install/plan/{p['id']}/apply", json={"confirm": True})
    assert r.status_code == 200, r.text
    return r.json()["install_id"]


def test_prune_dry_run_por_defecto_no_toca_nada(client):
    c, data = client
    _instalar(c, "dep-huerfana", auto=True)
    f = data / "skills" / "dep-huerfana" / "SKILL.md"
    r = c.post("/api/install/prune", json={})
    assert r.status_code == 200 and r.json()["dry_run"] is True and len(r.json()["orphans"]) == 1 and f.exists()


def test_prune_real_exige_confirmacion_y_no_acepta_cabecera_interna(client):
    c, data = client
    _instalar(c, "dep-huerfana", auto=True)
    f = data / "skills" / "dep-huerfana" / "SKILL.md"
    assert c.post("/api/install/prune", json={"dry_run": False}).status_code == 400                                  # sin confirm
    assert c.post("/api/install/prune", json={"dry_run": False, "confirm": True}, headers={"x-andromeda-internal": "1"}).status_code == 403
    assert f.exists()
    r = c.post("/api/install/prune", json={"dry_run": False, "confirm": True})
    assert r.status_code == 200 and r.json()["dry_run"] is False and len(r.json()["orphans"]) == 1 and not f.exists()


def test_prune_respeta_lo_que_instalo_el_usuario_y_lo_que_otro_necesita(client):
    c, data = client
    _instalar(c, "manual")                                                              # no auto: nunca es candidata
    _instalar(c, "dep-usada", auto=True)
    _instalar(c, "consumidor", depends=["dep-usada"])                                   # alguien la necesita
    r = c.post("/api/install/prune", json={"dry_run": False, "confirm": True}).json()
    assert r["orphans"] == [] and (data / "skills" / "manual" / "SKILL.md").exists() and (data / "skills" / "dep-usada" / "SKILL.md").exists()


def _poner_cuarentena(data):
    return iq.quarantine(im.get_state_dir(), plan_id="p-1", components=[{"kind": "skill", "id": "x", "source": "s", "version": "1"}],
                         blobs={"x": {"skills/x/SKILL.md": b"malo"}}, reason="prueba")


def test_quarantine_discard_borra_solo_esa_y_solo_a_peticion_humana(client):
    c, data = client
    q1, q2 = _poner_cuarentena(data), _poner_cuarentena(data)
    assert {i["id"] for i in c.get("/api/install/quarantine").json()["items"]} == {q1, q2}
    assert c.delete(f"/api/install/quarantine/{q1}", headers={"x-andromeda-internal": "1"}).status_code == 403
    assert len(c.get("/api/install/quarantine").json()["items"]) == 2
    r = c.delete(f"/api/install/quarantine/{q1}")
    assert r.status_code == 200 and r.json() == {"discarded": True}
    assert [i["id"] for i in c.get("/api/install/quarantine").json()["items"]] == [q2]


def test_quarantine_discard_id_invalido_y_desconocido(client):
    c, _ = client
    assert c.delete("/api/install/quarantine/..%2Fx").status_code in (400, 404)
    assert c.delete("/api/install/quarantine/malo").status_code == 400
    r = c.delete("/api/install/quarantine/q-000000000000")
    assert r.status_code == 200 and r.json() == {"discarded": False}
