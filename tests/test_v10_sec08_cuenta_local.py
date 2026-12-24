"""SEC-08 (Plan Maestro v10, G-026/G-029): bloqueo por usuario, alta cerrada tras la primera cuenta, nombres ASCII y
borrado de cuenta cloud con segundo paso. El modo sin cuenta no cambia."""
import pytest


@pytest.fixture
def aislado(tmp_path, monkeypatch):
    from app.routes import auth
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(auth, "_FALLOS", {})

    async def _nada(*a, **k):
        return None
    monkeypatch.setattr(auth.asyncio, "sleep", _nada)
    return auth


@pytest.mark.asyncio
async def test_segundo_registro_sin_sesion_rechazado(app_client, aislado):
    assert (await app_client.post("/api/auth/register", json={"username": "pau", "password": "clave-larga-1"})).status_code == 200
    r = await app_client.post("/api/auth/register", json={"username": "otro", "password": "clave-larga-2"})
    assert r.status_code == 403 and r.json()["error_key"] == "err.register_closed"


@pytest.mark.asyncio
async def test_la_primera_cuenta_si_puede_dar_de_alta(app_client, aislado):
    tok = (await app_client.post("/api/auth/register", json={"username": "pau", "password": "clave-larga-1"})).json()["token"]
    r = await app_client.post("/api/auth/register", json={"username": "otro", "password": "clave-larga-2"},
                              headers={"Authorization": f"Bearer {tok}"})
    assert r.status_code == 200


@pytest.mark.asyncio
@pytest.mark.parametrize("nombre", ["раu", "pau ñ", "ab", "-pau", "a" * 33])
async def test_nombres_no_ascii_o_raros_rechazados(app_client, aislado, nombre):
    r = await app_client.post("/api/auth/register", json={"username": nombre, "password": "clave-larga-1"})
    assert r.status_code == 400


@pytest.mark.asyncio
async def test_bloqueo_por_usuario_y_desbloqueo_al_acertar(app_client, aislado):
    await app_client.post("/api/auth/register", json={"username": "pau", "password": "clave-larga-1"})
    for i in range(aislado._LOCK_AFTER):
        assert (await app_client.post("/api/auth/login", json={"username": "pau", "password": f"mala{i}"})).status_code == 401
    r = await app_client.post("/api/auth/login", json={"username": "pau", "password": "clave-larga-1"})
    assert r.status_code == 429 and r.json()["error_key"] == "err.login_locked" and int(r.headers["retry-after"]) > 0
    # otro usuario no queda bloqueado por los fallos de «pau»
    assert (await app_client.post("/api/auth/login", json={"username": "ana", "password": "x"})).status_code == 401
    aislado._FALLOS["pau"] = (aislado._LOCK_AFTER, 0.0)                     # pasa el tiempo de bloqueo
    assert (await app_client.post("/api/auth/login", json={"username": "pau", "password": "clave-larga-1"})).status_code == 200
    assert "pau" not in aislado._FALLOS


def test_el_bloqueo_crece_y_tiene_tope():
    from app.routes import auth
    auth._FALLOS.pop("x-sec08", None)
    for _ in range(auth._LOCK_AFTER + 20):
        auth._anota_fallo("x-sec08", now=1000.0)
    assert auth._bloqueado("x-sec08", now=1000.0) == auth._LOCK_MAX_S
    auth._FALLOS.pop("x-sec08", None)


@pytest.mark.asyncio
async def test_borrar_cuenta_cloud_exige_confirmacion(app_client, monkeypatch):
    from app.routes import cloud_routes
    borradas = []
    monkeypatch.setattr(cloud_routes.cloud, "delete_account", lambda *a, **k: borradas.append(1) or True)
    r = await app_client.request("DELETE", "/api/cloud/account", json={"confirm": "si"})
    assert r.status_code == 400 and borradas == []
    r = await app_client.request("DELETE", "/api/cloud/account", json={"confirm": "DELETE"})
    assert r.status_code == 200 and borradas == [1]


@pytest.mark.asyncio
async def test_modo_sin_cuenta_intacto(app_client, aislado):
    assert (await app_client.get("/api/auth/status")).status_code == 200
    assert (await app_client.get("/api/health")).status_code in (200, 503)
