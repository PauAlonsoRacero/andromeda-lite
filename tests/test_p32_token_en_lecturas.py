"""P32: con la interfaz servida por el propio backend (escritorio), también las LECTURAS de /api exigen el token
(cabecera o cookie HttpOnly SameSite=Strict que pone index.html). /api/health* sigue pública."""
import os

import pytest
from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.testclient import TestClient

from app.middleware_security import COOKIE_NAME, CsrfGuardMiddleware, session_cookie_header

TOKEN = os.environ.get("ANDROMEDA_SESSION_TOKEN", "andromeda-test-session-token")


def _app(gate: bool):
    app = FastAPI()
    app.state.session_token = TOKEN
    app.state.token_on_reads = gate
    app.add_middleware(CsrfGuardMiddleware)

    @app.get("/api/memory/list")
    async def lista():
        return {"items": [1]}

    @app.get("/api/health/instance")
    async def inst():
        return {"ok": True}

    @app.get("/")
    async def index():
        return HTMLResponse("<html></html>", headers={"Set-Cookie": session_cookie_header(TOKEN)})
    return app


@pytest.mark.parametrize("ruta", ["/api/memory/list"])
def test_lectura_sin_token_403(ruta):
    with TestClient(_app(True), headers={"X-Andromeda-Token": ""}) as c:
        assert c.get(ruta).status_code == 403


def test_lectura_con_cabecera_o_cookie():
    with TestClient(_app(True), headers={"X-Andromeda-Token": ""}) as c:
        assert c.get("/api/memory/list", headers={"X-Andromeda-Token": TOKEN}).status_code == 200
        c.cookies.set(COOKIE_NAME, TOKEN)
        assert c.get("/api/memory/list").status_code == 200
        c.cookies.set(COOKIE_NAME, "malo")
        assert c.get("/api/memory/list").status_code == 403


def test_cookie_no_vale_para_escribir():
    """La cookie viaja sola: solo autoriza lecturas. Escribir sigue exigiendo la cabecera."""
    app = _app(True)

    @app.post("/api/x")
    async def x():
        return {}
    with TestClient(app, headers={"X-Andromeda-Token": ""}) as c:
        c.cookies.set(COOKIE_NAME, TOKEN)
        assert c.post("/api/x", json={}).status_code == 403


def test_health_publica_y_sin_puerta_en_modo_servidor():
    with TestClient(_app(True), headers={"X-Andromeda-Token": ""}) as c:
        assert c.get("/api/health/instance").status_code == 200
    with TestClient(_app(False), headers={"X-Andromeda-Token": ""}) as c:
        assert c.get("/api/memory/list").status_code == 200        # Docker/nginx: la UI no la sirve el backend


def test_index_pone_cookie_httponly_samesite_strict():
    h = session_cookie_header(TOKEN)
    assert f"{COOKIE_NAME}={TOKEN}" in h and "HttpOnly" in h and "SameSite=Strict" in h and "Path=/" in h


def test_host_falso_403_y_text_plain_415():
    app = _app(True)

    @app.post("/api/y")
    async def y():
        return {}
    with TestClient(app) as c:
        assert c.get("/api/memory/list", headers={"Host": "evil.example"}).status_code == 403
        assert c.post("/api/y", content=b"x", headers={"Content-Type": "text/plain"}).status_code == 415


def test_el_backend_real_activa_la_puerta_al_servir_la_interfaz():
    import inspect

    import app as paquete
    src = inspect.getsource(paquete)
    assert "token_on_reads = True" in src and "session_cookie_header(" in src


def test_rutas_que_empiezan_por_session_no_quedan_publicas():
    app = _app(True)

    @app.get("/api/session/{cid}/events")
    async def ev(cid: str):
        return {"count": 1}
    with TestClient(app, headers={"X-Andromeda-Token": ""}) as c:
        assert c.get("/api/session/c1/events").status_code == 403
