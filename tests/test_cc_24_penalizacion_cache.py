"""CC-24: aviso previo de la penalización de caché al cambiar de modelo y contraste con la penalización medida (simulada, sin Ollama)."""
import pytest

from app.context.meter import ContextMeter, Usage
from app.core import cache_penalty as cp


def _muestras(modelo, n=5, tps=400.0, tokens=2000, load_ms=0.0):
    return [{"model": modelo, "prompt_eval_count": tokens, "prompt_eval_ms": tokens / tps * 1000, "load_ms": load_ms, "truncated": 0} for _ in range(n)]


def test_el_aviso_coincide_con_la_penalizacion_medida():
    destino = _muestras("b", tps=400.0) + [{"model": "b", "prompt_eval_count": 10, "prompt_eval_ms": 5, "load_ms": 4200, "truncated": 0}]
    est = cp.estimate_switch(6000, from_model="a", to_model="b", target_samples=destino, target_loaded=False)
    assert est["applies"] and est["basis"] == "measured" and est["reprocess_tokens"] == 6000
    assert est["prefill_seconds"] == 15.0 and est["load_seconds"] == 4.2 and est["seconds"] == 19.2
    # primer turno real tras el cambio (simulado: 6000 tokens a 380 tok/s y carga de 4,5 s)
    real = cp.measure({"prompt_eval_count": 6000, "prompt_eval_ms": 6000 / 380 * 1000, "load_ms": 4500})
    c = cp.compare(est, real)
    assert c["within"] is True and c["error"] < 0.1
    # un aviso que se equivoca mucho se declara como tal
    assert cp.compare({"seconds": 3.0}, real)["within"] is False


def test_sin_muestras_no_se_inventan_segundos():
    est = cp.estimate_switch(5000, from_model="a", to_model="b", target_samples=_muestras("b", n=2))
    assert est["applies"] and est["seconds"] is None and est["basis"] == "unmeasured" and est["load_unknown"] and est["notify"]
    assert cp.compare(est, {"seconds": 12.0}) ["within"] is None


def test_mismo_modelo_o_sin_contexto_no_aplica():
    assert cp.estimate_switch(5000, from_model="a", to_model="a")["applies"] is False
    assert cp.estimate_switch(0, from_model="a", to_model="b")["applies"] is False
    assert cp.estimate_switch(5000, from_model="a", to_model="")["applies"] is False


def test_modelo_ya_cargado_no_suma_carga_y_pequeno_no_molesta():
    est = cp.estimate_switch(100, from_model="a", to_model="b", target_samples=_muestras("b", tps=400.0) + [{"model": "b", "load_ms": 9000, "prompt_eval_count": 1, "prompt_eval_ms": 1}],
                             target_loaded=True)
    assert est["load_seconds"] is None and est["seconds"] == 0.2 and est["notify"] is False


def test_muestras_truncadas_o_cortas_no_cuentan():
    mal = [{"model": "b", "prompt_eval_count": 50, "prompt_eval_ms": 1, "load_ms": 0, "truncated": 0}] * 5 + \
          [{"model": "b", "prompt_eval_count": 4000, "prompt_eval_ms": 10, "load_ms": 0, "truncated": 1}] * 5
    assert cp.estimate_switch(1000, from_model="a", to_model="b", target_samples=mal)["seconds"] is None


def test_registro_local_solo_cifras(tmp_path):
    est = cp.estimate_switch(6000, from_model="a", to_model="b", target_samples=_muestras("b"), target_loaded=True)
    row = cp.record(tmp_path, est, cp.measure({"prompt_eval_count": 6000, "prompt_eval_ms": 15000, "load_ms": 0}))
    assert row["compare"]["within"] is True and cp.history(tmp_path)[-1]["to"] == "b"
    for _ in range(cp.MAX_LOG + 5):
        cp.record(tmp_path, est, {"seconds": 1})
    assert len(cp.history(tmp_path, 10_000)) == cp.MAX_LOG


def test_con_el_meter_real_y_la_ruta_http(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws0")); (tmp_path / "ws0").mkdir()
    from app import create_app
    app = create_app()
    with TestClient(app, base_url="http://127.0.0.1:8771") as c:
        h = {"X-Andromeda-Token": app.state.session_token, "Origin": "http://127.0.0.1:8771"}
        from app.routes.agent import _meter
        m = _meter()
        import inspect as _i
        campos = list(_i.signature(Usage).parameters)
        for _ in range(4):
            kw = dict(model="b", num_ctx=8192, prompt_eval_count=2000, eval_count=50, prompt_chars=8000, lang="es", total_ms=6000.0, load_ms=0.0,
                      prompt_eval_ms=5000.0, eval_ms=100.0)
            m.record(Usage(**{k: v for k, v in kw.items() if k in campos}))
        r = c.post("/api/cc/model-switch/estimate", headers=h, json={"from_model": "a", "to_model": "b", "prompt_tokens": 4000, "target_loaded": True})
        j = r.json()
        assert r.status_code == 200 and j["basis"] == "measured" and j["seconds"] == pytest.approx(10.0, abs=0.2)
        r2 = c.post("/api/cc/model-switch/measure", headers=h, json={"estimate": j, "first_turn": {"prompt_eval_count": 4000, "prompt_eval_ms": 10500, "load_ms": 0}})
        assert r2.json()["compare"]["within"] is True
        assert c.get("/api/cc/model-switch/history", headers=h).json()["history"][-1]["to"] == "b"
        assert c.post("/api/cc/model-switch/estimate", headers=h, json={"from_model": "a"}).status_code == 400
