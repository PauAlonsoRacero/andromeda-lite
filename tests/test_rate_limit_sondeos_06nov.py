"""El límite de peticiones no debe cortar los sondeos de la interfaz (registro de Pau, 06/11/2026: 558 respuestas 429 durante un
trabajo del agente; se rechazaron POST /api/agent/jobs y PUT /api/uistate/...)."""
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.middleware import RateLimitMiddleware


def _app() -> TestClient:
    app = FastAPI()
    app.add_middleware(RateLimitMiddleware, enabled=True)

    @app.get("/api/agent/jobs/{jid}")
    def poll(jid: str):
        return {"status": "running"}

    @app.post("/api/agent/jobs")
    def crear():
        return {"job_id": "x"}

    @app.post("/api/diagnostics/client")
    def cliente():
        return {"ok": True}

    @app.post("/api/chat")
    def chat():
        return {"ok": True}

    return TestClient(app)


def test_sondeos_get_no_agotan_el_limite():
    c = _app()
    for _ in range(450):                                    # ~1 min de sondeo a 140 ms
        assert c.get("/api/agent/jobs/abc").status_code == 200
    assert c.post("/api/agent/jobs").status_code == 200    # el mensaje del usuario sigue entrando


def test_registro_de_pantalla_sin_limite():
    c = _app()
    for _ in range(260):
        assert c.post("/api/diagnostics/client").status_code == 200


def test_el_chat_sigue_limitado():
    c = _app()
    codes = [c.post("/api/chat").status_code for _ in range(22)]
    assert codes[:20] == [200] * 20 and codes[20] == 429


def test_escrituras_siguen_limitadas():
    c = _app()
    codes = [c.post("/api/agent/jobs").status_code for _ in range(202)]
    assert 429 in codes
