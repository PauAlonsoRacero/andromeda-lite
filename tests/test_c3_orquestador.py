"""C3 · orquestador en el camino de ESCRITORIO (sin streaming): modelo pedido, razonamiento según el nivel y guía de calidad.

Medido con Ollama real (18-dic): pedir `gemma4:12b` respondía `phi3.5:3.8b`; con el modelo bien servido, gemma4 razonaba
siempre (≈1.100 tokens ocultos, 28 s para una pregunta de una línea); y el aviso «Búsqueda web» del propio sistema activaba
la guía de páginas web (≈1.600 caracteres de más en el prompt).
"""
import asyncio
import logging

logging.disable(logging.CRITICAL)


def _client(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    from fastapi.testclient import TestClient
    from app import create_app
    return TestClient(create_app())


def _capture(monkeypatch, calls):
    import app.core.executor as ex

    async def modelo(specialist, prompt, config, **kw):
        calls.append({"model": specialist.model_name, "config": config, **kw})
        return {"specialist_id": specialist.id, "model_name": specialist.model_name, "content": "11.",
                "latency_ms": 5.0, "success": True, "ttft_ms": 2.0}
    monkeypatch.setattr(ex, "call_with_fallback", modelo)


def test_modelo_forzado_se_sirve_en_el_camino_sin_streaming(tmp_path, monkeypatch):
    calls = []
    _capture(monkeypatch, calls)
    with _client(tmp_path, monkeypatch) as c:
        c.app.state.registry.set_available_models(["phi3.5:3.8b", "gemma4:12b", "gemma4:26b"])
        r = c.post("/api/chat", json={"prompt": "¿Cuánto es 2+2?", "force_model": "gemma4:12b", "stream": False}).json()
    assert calls and calls[0]["model"] == "gemma4:12b"
    # Sin mapa de niveles: nunca «baja» a otro modelo distinto del pedido.
    assert set(calls[0]["models_by_level"].values()) == {"gemma4:12b"}
    assert r["models_used"] == {"generalist": "gemma4:12b"}


def test_nivel_del_turno_llega_al_ejecutor(tmp_path, monkeypatch):
    calls = []
    _capture(monkeypatch, calls)
    with _client(tmp_path, monkeypatch) as c:
        c.app.state.registry.set_available_models(["gemma4:12b"])
        c.post("/api/chat", json={"prompt": "hola", "force_model": "gemma4:12b", "power_level": "mid", "stream": False})
        c.post("/api/chat", json={"prompt": "hola", "stream": False})
    assert calls[0]["config"]["power_level"] == "mid"
    assert calls[1]["config"]["power_level"] in ("low", "mid", "high", "ultra")    # el decidido por el orquestador lineal


def test_el_ejecutor_envia_think_segun_el_nivel(monkeypatch):
    import httpx
    import app.core.executor as ex
    from app.models.schemas import SpecialistProfile
    enviados = []

    class R:
        status_code = 200
        def raise_for_status(self): pass
        def json(self): return {"message": {"content": "11"}, "done": True}

    async def post(self, url, json=None, **kw):
        enviados.append(json)
        return R()
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    spec = SpecialistProfile(id="generalist", name="g", description="", domain="general", system_prompt="", model_name="gemma4:12b")
    for nivel in ("mid", "high", None):
        asyncio.run(ex._call_specialist(spec, "hola", {"ollama_url": "http://127.0.0.1:9", "power_level": nivel}))
    enviados = [e for e in enviados if "messages" in (e or {})]          # fuera /api/show (presupuesto de contexto)
    assert enviados[0]["think"] is False and enviados[1]["think"] is True and "think" not in enviados[2]


def test_guia_de_calidad_solo_con_lo_que_escribe_el_usuario():
    from app.core.craft import guidance_for, user_texts
    assert guidance_for(user_texts("¿qué hora es en Madrid?")) == ""
    hist = [{"role": "user", "content": "hazme una página web de una panadería"}, {"role": "assistant", "content": "…"}]
    assert "PÁGINA WEB" in guidance_for(user_texts("mejora el diseño", hist))


def test_el_aviso_de_busqueda_web_no_activa_la_guia(tmp_path, monkeypatch):
    calls = []
    _capture(monkeypatch, calls)
    with _client(tmp_path, monkeypatch) as c:
        c.app.state.registry.set_available_models(["gemma4:12b"])
        c.post("/api/chat", json={"prompt": "¿qué hora es en Madrid?", "stream": False})
    from app.core.craft import guidance_for
    assert guidance_for(calls[0]["config"]["craft_text"]) == ""
