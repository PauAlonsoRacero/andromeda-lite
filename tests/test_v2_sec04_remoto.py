"""V2-SEC-04 (maestro ver4.2), parte aplicable en Linux/servidor: remoto sin autenticación no arranca, «testclient» solo vale
en pruebas, el WebSocket pasa por las mismas barreras de origen de red/Host que HTTP, y Host/Origin/CSRF siguen cerrados."""
import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app import create_app
from app import middleware_security as ms


@pytest.fixture
def entorno(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws"))
    (tmp_path / "ws").mkdir()
    for k in ("ANDROMEDA_ALLOW_REMOTE", "ANDROMEDA_AUTH_REQUIRED", "ANDROMEDA_TRUSTED_CIDR"):
        monkeypatch.delenv(k, raising=False)
    return monkeypatch


# ── remoto sin auth no arranca ───────────────────────────────────────────────────────────────────────────────────
def test_remoto_sin_autenticacion_no_arranca(entorno):
    entorno.setenv("ANDROMEDA_ALLOW_REMOTE", "1")
    with pytest.raises(RuntimeError, match="ANDROMEDA_AUTH_REQUIRED"):
        create_app()
    entorno.setenv("ANDROMEDA_AUTH_REQUIRED", "0")
    with pytest.raises(RuntimeError, match="ANDROMEDA_AUTH_REQUIRED"):
        create_app()


def test_remoto_con_autenticacion_arranca(entorno):
    entorno.setenv("ANDROMEDA_ALLOW_REMOTE", "1")
    entorno.setenv("ANDROMEDA_AUTH_REQUIRED", "1")
    assert create_app() is not None


def test_local_sin_autenticacion_sigue_arrancando(entorno):
    assert create_app() is not None


# ── «testclient» no es loopback fuera de pruebas ─────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("entorno_app,esperado", [("test", True), ("production", False), ("development", False), ("", False)])
def test_testclient_solo_en_pruebas(monkeypatch, entorno_app, esperado):
    monkeypatch.setenv("ANDROMEDA_ENVIRONMENT", entorno_app)
    monkeypatch.delenv("ANDROMEDA_TRUSTED_CIDR", raising=False)
    assert ms.client_allowed("testclient") is esperado
    assert ms.client_allowed("127.0.0.1") and ms.client_allowed("::1")
    assert not ms.client_allowed("10.1.2.3") and not ms.client_allowed("")


# ── WebSocket: mismas barreras de red y Host que HTTP ────────────────────────────────────────────────────────────
def test_websocket_desde_ip_no_local_se_cierra_antes_de_aceptar(entorno):
    with TestClient(create_app(), client=("10.1.2.3", 50000)) as c:
        with pytest.raises(WebSocketDisconnect) as ei:
            with c.websocket_connect("/api/code/terminal/ws", headers={"host": "127.0.0.1:8000"}):
                pass
        assert ei.value.code == 1008


def test_websocket_con_host_ajeno_se_cierra(entorno):
    with TestClient(create_app(), client=("127.0.0.1", 50000)) as c:
        with pytest.raises(WebSocketDisconnect) as ei:
            with c.websocket_connect("/api/code/terminal/ws", headers={"host": "evil.example:8000"}):
                pass
        assert ei.value.code == 1008


# ── regresión: Host/Origin/CSRF siguen cerrados ─────────────────────────────────────────────────────────────────
def test_post_cruzado_y_host_ajeno_rechazados(entorno):
    with TestClient(create_app(), client=("127.0.0.1", 50000)) as c:
        tok = c.app.state.session_token
        base = {"x-andromeda-token": tok, "content-type": "application/json"}
        assert c.post("/api/auth/logout", headers={**base, "origin": "http://evil.example"}, content="{}").status_code == 403
        assert c.post("/api/auth/logout", headers={**base, "host": "evil.example"}, content="{}").status_code == 403
        assert c.post("/api/auth/logout", headers={"x-andromeda-token": "", "content-type": "text/plain"},
                      content="x").status_code == 403   # sin token
        assert c.post("/api/auth/logout", headers={"x-andromeda-token": tok, "content-type": "text/plain"},
                      content="x").status_code == 415
