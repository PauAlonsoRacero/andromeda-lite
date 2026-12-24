"""1.4 §9.1 — `andromeda doctor --model`: veredicto claro a partir de la ficha de fiabilidad del backend."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "cli"))
import andromeda_cli as cli  # noqa: E402


def _fake(profile, polls=1):
    estado = {"n": 0}

    def post(url, data, timeout=0):
        assert url.endswith("/api/agent/reliability") and data == {"model": "qwen3:8b"}
        return {"status": "running"}

    def get(url, timeout=0):
        assert "model=qwen3%3A8b" in url
        estado["n"] += 1
        return {"status": "running"} if estado["n"] < polls else profile
    return get, post


def test_modelo_fiable():
    get, post = _fake({"status": "done", "profile": {"tools_rating": "fiable", "recommended_mode": "native", "reason": "ok"}}, polls=3)
    r = cli.run_model_check("http://x", "qwen3:8b", get=get, post=post, sleep=lambda s: None)
    assert r["status"] == "ok" and r["rating"] == "fiable" and r["mode"] == "native"


def test_modelo_pequeno_se_avisa_como_fallo():
    get, post = _fake({"status": "done", "profile": {"tools_rating": "no", "recommended_mode": "text", "reason": "r"}})
    r = cli.run_model_check("http://x", "qwen3:8b", get=get, post=post, sleep=lambda s: None)
    assert r["status"] == "fail" and "demasiado pequeño" in r["msg"]


def test_irregular_es_aviso():
    get, post = _fake({"status": "done", "profile": {"tools_rating": "irregular", "recommended_mode": "structured", "reason": "r"}})
    assert cli.run_model_check("http://x", "qwen3:8b", get=get, post=post, sleep=lambda s: None)["status"] == "warn"


def test_error_de_la_prueba_y_tiempo_agotado():
    get, post = _fake({"status": "error", "error": "Ollama no responde"})
    r = cli.run_model_check("http://x", "qwen3:8b", get=get, post=post, sleep=lambda s: None)
    assert r["status"] == "error" and "Ollama no responde" in r["msg"]
    get2, post2 = _fake({"status": "running"}, polls=10 ** 9)
    r = cli.run_model_check("http://x", "qwen3:8b", get=get2, post=post2, sleep=lambda s: None, timeout=0.05)
    assert r["status"] == "error" and "a tiempo" in r["msg"]


def test_no_se_lanza_si_el_backend_rechaza():
    r = cli.run_model_check("http://x", "qwen3:8b", post=lambda *a, **k: {"error": "HTTP 400"}, get=lambda *a, **k: {})
    assert r["status"] == "error" and "No se pudo lanzar" in r["msg"]


def test_respuesta_con_detail_no_deja_esperando_cinco_minutos():
    r = cli.run_model_check("http://x", "m", post=lambda *a, **k: {"detail": "falta model"}, get=lambda *a, **k: {}, sleep=lambda s: None)
    assert r["status"] == "error" and "falta model" in r["msg"]
