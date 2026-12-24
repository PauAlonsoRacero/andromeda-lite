"""MOD-04 · un único contrato de estado del modelo: absent/loading/ready/degraded/error, causa + acción, sin texto crudo."""
import json
import re
from pathlib import Path

import pytest

from app.inference.model_state import ACTIONS, STATES, model_state

GB = 1_000_000_000


def _ps(vram=10, size=10, name="qwen3:14b", ctx=None):
    m = {"name": name, "size": size * GB, "size_vram": vram * GB}
    if ctx:
        m["context_length"] = ctx
    return {"models": [m]}


CASOS = {                                   # cada estado reproducible con datos de entrada concretos
    "absent": (dict(ps=None), "provider_down"),
    "absent_sin_modelo": (dict(ps={"models": []}, desired="x:1", installed=["y:2"]), "model_not_installed"),
    "loading": (dict(ps={"models": []}, desired="qwen3:14b", installed=["qwen3:14b"], loading=True), "loading"),
    "ready": (dict(ps=_ps(), desired="qwen3:14b"), "ok"),
    "ready_sin_cargar": (dict(ps={"models": []}, desired="qwen3:14b", installed=["qwen3:14b"]), "not_resident"),
    "degraded": (dict(ps=_ps(vram=6), desired="qwen3:14b"), "partial_gpu"),
    "error_ctx": (dict(ps=_ps(), desired="qwen3:14b", recent_usage=lambda n: {"num_ctx": 4096, "prompt_eval_count": 4096}), "ctx_full"),
    "error_proveedor": (dict(ps=None, provider_error=True), "provider_error"),
}
ESTADO = {"absent": "absent", "absent_sin_modelo": "absent", "loading": "loading", "ready": "ready", "ready_sin_cargar": "ready",
          "degraded": "degraded", "error_ctx": "error", "error_proveedor": "error"}


@pytest.mark.parametrize("nombre", list(CASOS))
def test_cada_estado_es_reproducible(nombre):
    kw, causa = CASOS[nombre]
    kw = dict(kw)
    ps = kw.pop("ps")
    r = model_state(ps, **kw)
    assert r["state"] == ESTADO[nombre] and r["state"] in STATES
    assert r["cause"] == causa
    assert r["action"] == ACTIONS[causa]
    assert set(r) >= {"state", "cause", "action", "model", "switch", "params"}


def test_los_cinco_estados_se_cubren():
    assert {ESTADO[n] for n in CASOS} == set(STATES)


def test_sin_texto_crudo_del_proveedor():
    """Ni la causa ni los parámetros contienen mensajes libres: solo códigos y cifras."""
    for kw, _ in CASOS.values():
        kw = dict(kw)
        r = model_state(kw.pop("ps"), **kw)
        assert re.fullmatch(r"[a-z_]+", r["cause"]) and re.fullmatch(r"[a-z_]+", r["action"])
        assert all(isinstance(v, (int, float)) for v in r["params"].values())
    sucio = {"models": [{"name": "m", "size": 1, "size_vram": 1, "error": "Traceback: boom at /usr/lib"}]}
    assert "Traceback" not in json.dumps(model_state(sucio))


def test_cambio_automatico_de_modelo_se_explica():
    sw = {"from_model": "gemma:9b", "to_model": "qwen3:14b", "reason": "stuck"}
    r = model_state(_ps(), desired="qwen3:14b", switch=sw)
    assert r["switch"] == {"from": "gemma:9b", "to": "qwen3:14b", "reason": "stuck"}
    assert model_state(_ps(), switch={"to_model": "q", "reason": "inventado"})["switch"]["reason"] == "stuck"   # razón desconocida no se filtra
    assert model_state(_ps())["switch"] is None


def test_proveedor_caido_y_recuperado():
    secuencia = [(_ps(), "ready"), (None, "absent"), (None, "absent"), ({"models": []}, "ready"), (_ps(), "ready")]
    visto = [model_state(ps, desired="qwen3:14b", installed=["qwen3:14b"] if ps is not None else None)["state"] for ps, _ in secuencia]
    assert visto == [e for _, e in secuencia]
    assert model_state(None)["action"] == "start_provider"


def test_endpoint_caido_y_recuperado(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app import create_app
    from app.routes import inference_health as ih
    estado = {"ps": None, "err": False}

    async def ps(_):
        return estado["ps"], estado["err"]

    async def tags(_):
        return ["qwen3:14b"]
    monkeypatch.setattr(ih, "fetch_ps_ex", ps)
    monkeypatch.setattr(ih, "fetch_installed", tags)
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    with TestClient(create_app()) as c:
        j = c.get("/api/inference/state?model=qwen3:14b").json()
        assert (j["state"], j["cause"], j["action"]) == ("absent", "provider_down", "start_provider")
        estado["ps"] = _ps()
        j = c.get("/api/inference/state?model=qwen3:14b").json()
        assert (j["state"], j["cause"]) == ("ready", "ok")
        estado["ps"], estado["err"] = None, True
        assert c.get("/api/inference/state").json()["state"] == "error"
        estado["ps"], estado["err"] = _ps(vram=3), False
        assert c.get("/api/inference/state?model=qwen3:14b").json()["state"] == "degraded"
        assert c.get("/api/inference/state?model=otro:1").json()["cause"] == "model_not_installed"
        c.app.state.model_switch = {"from_model": "a", "to_model": "qwen3:14b", "reason": "unverified"}
        assert c.get("/api/inference/state?model=qwen3:14b").json()["switch"]["reason"] == "unverified"


def test_la_interfaz_tiene_un_solo_componente_de_estado():
    """SysIndicator e InferenceHealth consumen el mismo servicio/componente; ninguno calcula el estado por su cuenta."""
    fe = Path("frontend/src")
    assert (fe / "components/ModelStatus.jsx").exists() and (fe / "services/modelState.js").exists()
    for f in ("components/SysIndicator.jsx", "components/InferenceHealth.jsx"):
        assert "ModelStatus" in (fe / f).read_text(), f
    assert "ollamaDot" not in (fe / "components/SysIndicator.jsx").read_text()
