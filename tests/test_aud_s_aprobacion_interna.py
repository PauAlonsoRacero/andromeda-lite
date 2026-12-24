"""AUD-S: una llamada interna del backend (cabecera interna) nunca puede llamar a una ruta de aprobación."""
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.middleware_security import CsrfGuardMiddleware


def _app():
    app = FastAPI()
    app.add_middleware(CsrfGuardMiddleware)
    app.state.session_token = "tok-humano"
    app.state.internal_token = "tok-interno"

    @app.post("/api/art/a1/data/sources/s1/approve")
    async def approve():
        return {"ok": True}

    @app.post("/api/art/a1/other")
    async def other():
        return {"ok": True}
    return TestClient(app, base_url="http://localhost")


def test_interna_no_aprueba_pero_la_persona_si():
    c = _app()
    h = {"Content-Type": "application/json"}
    assert c.post("/api/art/a1/data/sources/s1/approve", json={}, headers={**h, "X-Andromeda-Internal": "tok-interno"}).status_code == 403
    assert c.post("/api/art/a1/data/sources/s1/approve", json={}, headers={**h, "X-Andromeda-Token": "tok-humano", "X-Andromeda-Internal": "tok-interno"}).status_code == 403
    assert c.post("/api/art/a1/other", json={}, headers={**h, "X-Andromeda-Internal": "tok-interno"}).status_code == 200
    assert c.post("/api/art/a1/data/sources/s1/approve", json={}, headers={**h, "X-Andromeda-Token": "tok-humano"}).status_code == 200
