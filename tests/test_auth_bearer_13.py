"""1.3 — la cuenta viaja en Authorization: Bearer y X-Andromeda-Token queda para el token LOCAL (F21).
Antes la cuenta pisaba esa cabecera: con sesión iniciada, cada POST recibía 403 del middleware."""
import pytest
from fastapi.testclient import TestClient

from app import create_app


@pytest.fixture
def cliente(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path))
    with TestClient(create_app()) as c:
        yield c            # el cliente ya manda el token local en X-Andromeda-Token


def _alta(c, user="pau_test", pw="clave-larga-1"):
    r = c.post("/api/auth/register", json={"username": user, "password": pw})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def test_perfil_con_bearer_y_token_local_a_la_vez(cliente):
    token = _alta(cliente)
    assert cliente.headers.get("x-andromeda-token")                       # el local sigue ahí
    r = cliente.get("/api/auth/profile", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200 and r.json()["username"] == "pau_test"
    # el POST con cuenta + token local pasa el middleware (antes: 403)
    r = cliente.put("/api/auth/profile", headers={"Authorization": f"Bearer {token}"}, json={"display_name": "Pau"})
    assert r.status_code == 200, r.text


def test_sin_bearer_el_token_local_no_es_una_cuenta(cliente):
    _alta(cliente)
    assert cliente.get("/api/auth/profile").status_code == 401


def test_bearer_invalido_se_rechaza(cliente):
    _alta(cliente)
    assert cliente.get("/api/auth/profile", headers={"Authorization": "Bearer nope"}).status_code == 401


def test_cambiar_clave_conserva_la_sesion_actual_y_cierra_las_demas(cliente):
    t1 = _alta(cliente)
    t2 = cliente.post("/api/auth/login", json={"username": "pau_test", "password": "clave-larga-1"}).json()["token"]
    r = cliente.post("/api/auth/change-password", headers={"Authorization": f"Bearer {t1}"},
                     json={"current_password": "clave-larga-1", "new_password": "otra-clave-22"})
    assert r.status_code == 200, r.text
    assert cliente.get("/api/auth/profile", headers={"Authorization": f"Bearer {t1}"}).status_code == 200
    assert cliente.get("/api/auth/profile", headers={"Authorization": f"Bearer {t2}"}).status_code == 401


def test_logout_con_bearer_cierra_esa_sesion(cliente):
    t = _alta(cliente)
    assert cliente.post("/api/auth/logout", headers={"Authorization": f"Bearer {t}"}).status_code == 200
    assert cliente.get("/api/auth/profile", headers={"Authorization": f"Bearer {t}"}).status_code == 401


def test_compatibilidad_cabecera_antigua_de_cuenta(cliente):
    """Clientes anteriores mandaban el token de cuenta en X-Andromeda-Token: GET sigue funcionando (sin pasar por el POST)."""
    t = _alta(cliente)
    r = cliente.get("/api/auth/profile", headers={"X-Andromeda-Token": t})
    assert r.status_code == 200
