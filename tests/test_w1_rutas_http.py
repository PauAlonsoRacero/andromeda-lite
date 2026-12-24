"""W1-5 — pruebas HTTP (TestClient) de las rutas AD4 sin prueba propia: backends (deactivate/chain/gate), llamacpp, models-supply,
decisions y decision-thresholds. Las de solo lectura devuelven 405 a POST/PUT/DELETE."""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core import backend_caps, backend_chain, decision_registry as reg
from app.core import paths
from app.eval import thresholds
from app.routes import ad4_backends, ad4_decisions, ad4_models, ad4_thresholds


@pytest.fixture(autouse=True)
def datos(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.setenv(paths.ENV_VAR, str(tmp_path))
    monkeypatch.setenv("ANDROMEDA_DECISION_THRESHOLDS_FILE", str(tmp_path / "umbrales.json"))
    for k in ("ANDROMEDA_AD4_DECIDE", "ANDROMEDA_BACKEND_CHAIN", "ANDROMEDA_DECISION_GUARANTEES"):
        monkeypatch.delenv(k, raising=False)
    backend_chain.reset()


@pytest.fixture
def c():
    app = FastAPI()
    app.include_router(ad4_backends.router)
    app.include_router(ad4_models.supply_router, prefix="/api/models-supply")
    app.include_router(ad4_models.llamacpp_router, prefix="/api/llamacpp")
    app.include_router(ad4_decisions.router)
    app.include_router(ad4_thresholds.router)
    return TestClient(app)


def _perfil(c, bid="llama"):
    return c.post("/api/backends/profiles", json={"id": bid, "kind": "openai_compat", "base_url": "http://127.0.0.1:9"})


# ── /api/backends ─────────────────────────────────────────────────────────────────────────────────────────────────────
def test_backends_deactivate(c):
    assert _perfil(c).json()["ok"]
    backend_caps.save_result("llama", "m1", "1", {"turn": {"available": True, "reason": None}})
    assert c.post("/api/backends/llama/activate", json={"model": "m1"}).json() == {"ok": True}
    assert next(b for b in c.get("/api/backends").json()["backends"] if b["id"] == "llama")["enabled"] is True
    assert c.post("/api/backends/llama/deactivate").json() == {"ok": True}
    assert next(b for b in c.get("/api/backends").json()["backends"] if b["id"] == "llama")["enabled"] is False
    assert c.post("/api/backends/nope/deactivate").json() == {"ok": False}
    assert c.get("/api/backends/llama/deactivate").status_code == 405


def test_backends_chain_put(c):
    assert _perfil(c).json()["ok"]
    r = c.put("/api/backends/chain", json={"order": ["ollama", "llama"]})
    assert r.status_code == 200 and r.json() == {"ok": True, "order": ["ollama", "llama"]}
    assert c.get("/api/backends").json()["chain"]["order"] == ["ollama", "llama"]
    assert c.put("/api/backends/chain", json={"order": ["ollama", "zzz"]}).status_code == 400
    assert c.put("/api/backends/chain", json={"order": []}).status_code == 400
    assert c.put("/api/backends/chain", json={"order": ["ollama", "ollama"]}).status_code == 400
    assert c.put("/api/backends/chain", json={}).status_code == 422
    assert c.put("/api/backends/chain", json={"order": "ollama"}).status_code == 422
    assert c.get("/api/backends").json()["chain"]["order"] == ["ollama", "llama"]          # los rechazos no cambian nada


def test_backends_gate(c):
    g = c.get("/api/backends/gate", params={"backend_id": "ollama", "model": "m1"}).json()
    assert g["ok"] is False and g["disabled"][0]["capability"] == "logprobs"               # por defecto requiere logprobs
    backend_caps.save_result("ollama", "m1", "1", {"logprobs": {"available": True, "reason": None}, "tools": {"available": False, "reason": "no"}})
    assert c.get("/api/backends/gate", params={"backend_id": "ollama", "model": "m1"}).json() == {"ok": True, "disabled": []}
    g = c.get("/api/backends/gate", params={"backend_id": "ollama", "model": "m1", "requires": "logprobs,tools"}).json()
    assert g["ok"] is False and [d["capability"] for d in g["disabled"]] == ["tools"] and g["disabled"][0]["reason"] == "no"
    assert c.get("/api/backends/gate", params={"backend_id": "ollama"}).status_code == 422  # falta model
    assert c.post("/api/backends/gate").status_code in (404, 405, 422)


# ── /api/models-supply ─────────────────────────────────────────────────────────────────────────────────────────────────
def test_models_supply_flujo(c, tmp_path):
    assert c.get("/api/models-supply").json() == {"models": []}
    g = tmp_path / "m.gguf"
    g.write_bytes(b"GGUF" + b"\0" * 64)
    pv = c.post("/api/models-supply/preview", json={"path": str(g), "name": "m", "license": "mit"}).json()
    assert pv["allowed"] is True and pv["format"] == "gguf"
    assert c.post("/api/models-supply/preview", json={"path": str(tmp_path / "nada.gguf")}).json()["allowed"] is False
    assert c.post("/api/models-supply/preview", content="no json").json()["allowed"] is False   # cuerpo no JSON: tolerado
    r = c.post("/api/models-supply/register", json={"path": str(g), "name": "m", "license": "mit"})
    assert r.status_code == 200 and r.json()["name"] == "m" and len(r.json()["sha256"]) == 64
    assert [m["name"] for m in c.get("/api/models-supply").json()["models"]] == ["m"]
    assert c.post("/api/models-supply/verify", json={"name": "m"}).json()["ok"] is True
    g.write_bytes(b"GGUF" + b"\1" * 64)                                                         # manipulado tras registrar
    v = c.post("/api/models-supply/verify", json={"name": "m"}).json()
    assert v["ok"] is False
    bad = tmp_path / "w.bin"
    bad.write_bytes(b"\x80\x04" + b"x" * 40)
    assert c.post("/api/models-supply/register", json={"path": str(bad), "name": "w"}).status_code == 422
    assert c.post("/api/models-supply/register", json={"path": str(g), "name": "m2", "sha256": "0" * 64}).status_code == 422
    assert c.delete("/api/models-supply", params={"name": "m"}).json() == {"removed": True}
    assert c.delete("/api/models-supply", params={"name": "m"}).json() == {"removed": False}
    assert c.put("/api/models-supply").status_code == 405


# ── /api/llamacpp ──────────────────────────────────────────────────────────────────────────────────────────────────────
def test_llamacpp_estado_config_y_medicion(c):
    s = c.get("/api/llamacpp").json()
    assert s["enabled"] is False and s["running"] is False and s["measurements"] == {}
    assert c.post("/api/llamacpp/command", json={"model": "nada"}).status_code == 422          # sin manifiesto
    assert c.post("/api/llamacpp/start", json={"model": "nada"}).status_code == 409           # desactivado
    cfg = c.post("/api/llamacpp/config", json={"ctx_size": 4096}).json()
    assert cfg["ctx_size"] == 4096 and "measurements" not in cfg and cfg["enabled"] is False
    mala = c.post("/api/llamacpp/measurement", json={"model": "m", "option": "flash", "baseline": {"tps": [10, 10, 10]}, "candidate": {"tps": [9, 9, 9]}}).json()
    assert mala["approved"] is False and "más lenta" in mala["reason"]
    buena = c.post("/api/llamacpp/measurement", json={"model": "m", "option": "kv_q8", "baseline": {"tps": [10, 10, 10]}, "candidate": {"tps": [12, 12, 12]}}).json()
    assert buena["approved"] is True and buena["gain"] == pytest.approx(0.2)
    poca = c.post("/api/llamacpp/measurement", json={"model": "m", "option": "x", "baseline": {"tps": [10]}, "candidate": {"tps": [12]}}).json()
    assert poca["approved"] is False and "insuficientes" in poca["reason"]
    assert c.post("/api/llamacpp/measurement", json={}).json()["approved"] is False             # vacío: no lanza
    m = c.get("/api/llamacpp").json()["measurements"]["m"]
    assert m["kv_q8"]["approved"] is True and m["flash"]["approved"] is False
    assert c.post("/api/llamacpp/stop").json() == {"stopped": False}
    assert c.get("/api/llamacpp/measurement").status_code == 405


# ── /api/decisions (solo lectura) ───────────────────────────────────────────────────────────────────────────────────────
def test_decisions_solo_lectura(c):
    j = c.get("/api/decisions").json()
    assert j["enabled"] is False and len(j["decisiones"]) == len(reg.todas()) and j["problemas"] == []
    did = reg.todas()[0].id
    assert c.get(f"/api/decisions/{did}").json()["id"] == did
    assert c.get("/api/decisions/no.existe").status_code == 404
    assert c.get("/api/decisions/calibracion").json() == {"enabled": False, "registros": []}
    assert c.get("/api/decisions/sensibilidad").json() == {"enabled": False, "informes": []}
    for m in ("post", "put", "delete", "patch"):
        assert getattr(c, m)("/api/decisions").status_code == 405
        assert getattr(c, m)(f"/api/decisions/{did}").status_code == 405


def test_decisions_enabled_refleja_el_interruptor(c, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_AD4_DECIDE", "1")
    assert c.get("/api/decisions").json()["enabled"] is True


# ── /api/decision-thresholds (solo lectura) ─────────────────────────────────────────────────────────────────────────────
def test_decision_thresholds(c, tmp_path, monkeypatch):
    assert c.get("/api/decision-thresholds").json() == {"activo": False, "umbrales": []}
    assert c.get("/api/decision-thresholds/intencion").status_code == 404
    from app.core import decision_guarantees as g
    r = thresholds.RegistroUmbrales()
    r.registrar("intencion", "h1", g.certificar_umbral([(0.99, True)] * 300 + [(0.5, False)] * 100, objetivo=0.9))
    r.guardar(thresholds.ruta_por_defecto())
    lst = c.get("/api/decision-thresholds").json()
    assert [u["tipo"] for u in lst["umbrales"]] == ["intencion"] and lst["umbrales"][0]["automatizar"] is True
    d = c.get("/api/decision-thresholds/intencion").json()
    assert d["hash_decision"] == "h1" and d["activo"] is False
    monkeypatch.setenv("ANDROMEDA_DECISION_GUARANTEES", "1")
    assert c.get("/api/decision-thresholds").json()["activo"] is True
    for m in ("post", "put", "delete"):
        assert getattr(c, m)("/api/decision-thresholds").status_code == 405
        assert getattr(c, m)("/api/decision-thresholds/intencion").status_code == 405
