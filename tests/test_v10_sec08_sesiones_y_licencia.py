"""SEC-08 (Plan Maestro v10), segunda parte: sesiones visibles/revocables/rotables, reautenticación para exportar,
confirmación de la exportación cloud y licencia sin conexión frente al reloj."""
import time

import pytest


@pytest.fixture
def cuenta(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app import create_app
    from app.routes import auth
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(auth, "_FALLOS", {})
    with TestClient(create_app()) as c:
        tok = c.post("/api/auth/register", json={"username": "pau", "password": "clave-larga-1"}).json()["token"]
        yield c, tok


def _h(tok):
    return {"Authorization": f"Bearer {tok}"}


def test_lista_revoca_y_rota_sesiones(cuenta):
    c, t1 = cuenta
    t2 = c.post("/api/auth/login", json={"username": "pau", "password": "clave-larga-1"}).json()["token"]
    ss = c.get("/api/auth/sessions", headers=_h(t1)).json()["sessions"]
    assert len(ss) == 2 and sum(s["current"] for s in ss) == 1
    assert all(t1 not in str(s) and t2 not in str(s) for s in ss)                # nunca se expone el token
    otra = next(s for s in ss if not s["current"])
    assert c.delete(f"/api/auth/sessions/{otra['id']}", headers=_h(t1)).json()["revoked"] == 1
    assert c.get("/api/auth/sessions", headers=_h(t2)).status_code == 401       # la revocada ya no vale
    nuevo = c.post("/api/auth/sessions/rotate", headers=_h(t1)).json()["token"]
    assert c.get("/api/auth/sessions", headers=_h(t1)).status_code == 401       # el viejo, anulado
    assert c.get("/api/auth/sessions", headers=_h(nuevo)).status_code == 200


def test_revocar_con_id_raro_se_rechaza(cuenta):
    c, t = cuenta
    assert c.delete("/api/auth/sessions/'%20OR%201=1", headers=_h(t)).status_code in (400, 404)


def test_exportar_con_cuenta_pide_contrasena(cuenta):
    c, t = cuenta
    r = c.post("/api/backup/export", headers=_h(t), json={})
    assert r.status_code == 401 and r.json()["reauth"] is True
    assert c.post("/api/backup/export", headers=_h(t), json={"current_password": "mala-mala"}).status_code == 401
    ok = c.post("/api/backup/export", headers=_h(t), json={"current_password": "clave-larga-1"})
    assert ok.status_code == 200 and ok.json()["success"]


def test_exportar_sin_cuenta_no_cambia(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app import create_app
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    with TestClient(create_app()) as c:
        assert c.post("/api/backup/export").status_code == 200                  # Lite sin cuenta: intacto


def test_exportacion_cloud_exige_segundo_paso(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app import create_app
    from app.routes import cloud_routes
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    llamadas = []
    monkeypatch.setattr(cloud_routes.cloud, "export_data", lambda: llamadas.append(1) or {"ok": 1})
    with TestClient(create_app()) as c:
        assert c.get("/api/cloud/export").status_code == 400 and llamadas == []
        assert c.get("/api/cloud/export", params={"confirm": "EXPORT"}).status_code == 200 and llamadas == [1]


# ── licencia sin conexión ─────────────────────────────────────────────────────
def _licencia(tmp_path, monkeypatch, **claims):
    jwt = pytest.importorskip("jwt")
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    from app.cloud import client
    k = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pub = tmp_path / "pub.pem"
    pub.write_bytes(k.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
    lic = tmp_path / "lic.jwt"
    base = {"iss": "andromeda-cloud", "plan": "pro", "iat": int(time.time()), "exp": int(time.time()) + 3600}
    lic.write_text(jwt.encode({**base, **claims}, k, algorithm="RS256"))
    monkeypatch.setattr(client, "_PUBKEY_FILE", pub)
    monkeypatch.setattr(client, "_LICENSE_FILE", lic)
    monkeypatch.setattr(client, "_CLOCK_FILE", tmp_path / "clock.json")
    return client


def test_licencia_valida_y_reloj_retrasado(tmp_path, monkeypatch):
    client = _licencia(tmp_path, monkeypatch)
    assert client.current_plan() == "pro"
    real = time.time
    client._save_clock_mark(real() + 10 * 86400)                               # ya se vio una fecha 10 días después
    assert client.verify_local_license() is None and client.current_plan() == "free"
    monkeypatch.setattr(time, "time", real)


def test_licencia_emitida_en_el_futuro_o_sin_exp(tmp_path, monkeypatch):
    client = _licencia(tmp_path, monkeypatch, iat=int(time.time()) + 3600, exp=int(time.time()) + 7200)
    assert client.verify_local_license() is None
    client = _licencia(tmp_path, monkeypatch, exp=None)
    assert client.verify_local_license() is None
