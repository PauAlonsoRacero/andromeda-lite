"""QA-04 (Plan Maestro v10): hallazgos con su prueba escrita ANTES del arreglo (G-024/G-068 cerrados en SEC-09, G-026/G-029 en SEC-08).

Cada prueba está marcada `xfail(strict=True, raises=AssertionError)` con el ID y la causa exacta: falla por esa causa y no por
otra excepción. Al arreglar el hallazgo, la prueba pasa, `strict` convierte el XPASS en fallo y obliga a quitar la marca.
Trazabilidad completa en tests/manifests/trazabilidad.json.
"""
import pytest

CANARIO = "CANARIO-qa04-91c2"


def test_G024_el_cuerpo_de_una_clave_no_llega_al_diagnostico():
    from app.observability.tracing import _clip_body
    assert CANARIO not in _clip_body(('{"value": "%s"}' % CANARIO).encode(), "application/json")


def test_G024_un_formulario_con_contrasena_no_llega_al_diagnostico():
    from app.observability.tracing import _clip_body
    assert CANARIO not in _clip_body(f"username=a&password={CANARIO}".encode(), "application/x-www-form-urlencoded")


def test_G068_un_token_en_la_consulta_no_llega_al_diagnostico():
    from app.observability.tracing import _redact_pairs
    assert CANARIO not in _redact_pairs(f"token={CANARIO}&x=1")


@pytest.mark.asyncio
async def test_G026_intentos_fallidos_seguidos_bloquean_el_usuario(app_client, tmp_path, monkeypatch):
    import asyncio
    from app.routes import auth
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))               # users.db temporal
    monkeypatch.setattr(auth, "_FALLOS", {})                              # el bloqueo no se arrastra a otras pruebas
    monkeypatch.setattr(auth.asyncio, "sleep", _sin_espera) if hasattr(auth, "asyncio") else monkeypatch.setattr(asyncio, "sleep", _sin_espera)
    await app_client.post("/api/auth/register", json={"username": "pau", "password": "correcta-larga-123"})
    codigos = [(await app_client.post("/api/auth/login", json={"username": "pau", "password": f"mala-{i}"})).status_code
               for i in range(12)]
    assert 429 in codigos or 423 in codigos, codigos


async def _sin_espera(*a, **k):
    return None


@pytest.mark.asyncio
async def test_G029_borrar_la_cuenta_exige_confirmacion(app_client, monkeypatch):
    from app.routes import cloud_routes
    borradas = []
    monkeypatch.setattr(cloud_routes.cloud, "delete_account", lambda *a, **k: borradas.append(1) or True)
    await app_client.delete("/api/cloud/account")
    assert borradas == [], "se borró la cuenta sin pedir confirmación"
