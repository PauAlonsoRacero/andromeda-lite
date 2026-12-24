"""
F21 / F43 / F42 — CSRF, DNS rebinding y token de sesión.

Un POST "simple" (Content-Type: text/plain) desde una web ajena no necesita
preflight CORS; antes de este parche creaba y borraba archivos del workspace.
Estos tests deben FALLAR sin el middleware global y PASAR con él.

El conftest inyecta por defecto la cabecera X-Andromeda-Token en los clientes
de test; aquí se sobrescribe explícitamente para probar la ausencia/error.
"""
import json
import os

import pytest
from fastapi.testclient import TestClient

from app import create_app

TOKEN_HEADER = "X-Andromeda-Token"
EVIL = {"Origin": "https://evil.example"}


@pytest.fixture
def raw_client(tmp_path, monkeypatch):
    """Cliente SIN token por defecto y con workspace aislado."""
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path))
    app = create_app()
    with TestClient(app, headers={TOKEN_HEADER: ""}) as c:
        c.app_token = getattr(app.state, "session_token", "sin-token-aun")
        c.ws = tmp_path
        yield c


def _ws_file_exists(client, name):
    return any(client.ws.rglob(name))


def test_text_plain_con_origin_ajeno_no_escribe(raw_client):
    r = raw_client.post(
        "/api/files/write",
        content=json.dumps({"path": "pwn.txt", "content": "x"}),
        headers={**EVIL, "Content-Type": "text/plain"},
    )
    assert r.status_code == 403
    assert not _ws_file_exists(raw_client, "pwn.txt")


def test_text_plain_con_origin_ajeno_no_borra(raw_client):
    (raw_client.ws / "keep.txt").write_text("importante")
    r = raw_client.post(
        "/api/files/delete",
        content=json.dumps({"path": "keep.txt", "permanent": True, "confirm": True}),
        headers={**EVIL, "Content-Type": "text/plain"},
    )
    assert r.status_code == 403
    assert (raw_client.ws / "keep.txt").exists()


def test_sin_token_se_rechaza(raw_client):
    r = raw_client.post("/api/files/write", json={"path": "a.txt", "content": "x"})
    assert r.status_code in (401, 403)
    assert not _ws_file_exists(raw_client, "a.txt")


def test_token_incorrecto_se_rechaza(raw_client):
    r = raw_client.post("/api/files/write", json={"path": "a.txt", "content": "x"},
                        headers={TOKEN_HEADER: "no-es-el-token"})
    assert r.status_code in (401, 403)


def test_con_token_y_origin_propio_funciona(raw_client):
    r = raw_client.post(
        "/api/files/write",
        json={"path": "ok.txt", "content": "hola"},
        headers={TOKEN_HEADER: raw_client.app_token, "Origin": "http://testserver"},
    )
    assert r.status_code == 200, r.text
    assert _ws_file_exists(raw_client, "ok.txt")


def test_con_token_pero_origin_ajeno_se_rechaza(raw_client):
    r = raw_client.post(
        "/api/files/write", json={"path": "b.txt", "content": "x"},
        headers={TOKEN_HEADER: raw_client.app_token, **EVIL},
    )
    assert r.status_code == 403


def test_content_type_no_json_con_cuerpo_se_rechaza(raw_client):
    r = raw_client.post(
        "/api/files/write",
        content=json.dumps({"path": "c.txt", "content": "x"}),
        headers={TOKEN_HEADER: raw_client.app_token, "Content-Type": "text/plain"},
    )
    assert r.status_code in (400, 415)
    assert not _ws_file_exists(raw_client, "c.txt")


def test_host_ajeno_dns_rebinding(raw_client):
    r = raw_client.get("/api/health", headers={"Host": "attacker.example:8771"})
    assert r.status_code == 403


def test_get_con_host_local_sigue_funcionando(raw_client):
    r = raw_client.get("/api/health", headers={"Host": "127.0.0.1:8771"})
    assert r.status_code != 403


def test_todas_las_rutas_con_efectos_exigen_token(raw_client):
    """F43: el arreglo cubre TODOS los routers (mcp/call, mcp/keys, install-runtime…)."""
    # FastAPI reciente no aplana include_router (nodos _IncludedRouter), así que
    # se recorre el esquema OpenAPI, que lista todas las rutas reales.
    import re
    unsafe = {"post", "put", "patch", "delete"}
    checked, fallos = 0, []
    for path, ops in raw_client.app.openapi()["paths"].items():
        if not path.startswith("/api"):
            continue
        url = re.sub(r"\{[^}]+\}", "x", path)
        for m in unsafe & set(ops):
            r = raw_client.request(m.upper(), url, json={}, headers={**EVIL})
            checked += 1
            if r.status_code not in (401, 403):
                fallos.append((m.upper(), path, r.status_code))
    assert checked > 20, "el recorrido no encontró rutas: el test no prueba nada"
    assert not fallos, f"rutas con efectos sin protección: {fallos}"


def test_mcp_call_text_plain_origin_ajeno(raw_client):
    r = raw_client.post(
        "/api/mcp/call",
        content=json.dumps({"server": "x", "tool": "y", "arguments": {}}),
        headers={**EVIL, "Content-Type": "text/plain"},
    )
    assert r.status_code == 403


def test_cors_sin_credenciales(raw_client):
    r = raw_client.options(
        "/api/files/write",
        headers={"Origin": "http://localhost:5173",
                 "Access-Control-Request-Method": "POST"},
    )
    assert r.headers.get("access-control-allow-credentials") != "true"
    assert r.headers.get("access-control-allow-methods", "") != "*"


def test_index_html_lleva_el_token_de_sesion(tmp_path, monkeypatch):
    """La UI recibe el token inyectado en el index.html servido (mismo origen)."""
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text(
        "<html><head><title>x</title></head><body></body></html>", encoding="utf-8")
    monkeypatch.setenv("ANDROMEDA_FRONTEND_DIST", str(dist))
    app = create_app()
    with TestClient(app) as c:
        for ruta in ("/", "/ruta-spa-inexistente"):
            r = c.get(ruta)
            assert r.status_code == 200
            assert f'<meta name="andromeda-token" content="{app.state.session_token}">' in r.text
            assert "no-store" in r.headers["cache-control"]


def test_peticiones_sin_token_no_gastan_el_cubo_del_usuario(raw_client):
    """10-nov: una web ajena enviando escrituras sin token no puede agotar el límite de peticiones del usuario."""
    for _ in range(250):
        assert raw_client.post("/api/memory/consolidate", json={}, headers={**EVIL}).status_code in (401, 403)
