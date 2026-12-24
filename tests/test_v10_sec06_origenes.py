"""SEC-06 (Plan Maestro v10, G-018/019/020): orígenes de desarrollo, token del index.html y exposición de la API.

G-018 confirmada en BASE-01: en producción, `GET /` con `Origin: http://localhost:5173` devolvía el index.html con el token
de sesión y `Access-Control-Allow-Origin` para ese origen; cualquier servidor local en ese puerto podía leerlo y escribir."""
import pytest
from starlette.testclient import TestClient

BASE = "http://127.0.0.1:8771"


def _app(tmp_path, monkeypatch, entorno: str):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True, exist_ok=True)
    (dist / "index.html").write_text("<!doctype html><html><head><title>x</title></head><body></body></html>", encoding="utf-8")
    monkeypatch.setenv("ANDROMEDA_ENVIRONMENT", entorno)
    monkeypatch.setenv("ANDROMEDA_FRONTEND_DIST", str(dist))
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("ANDROMEDA_ALLOWED_ORIGINS", raising=False)
    from app import create_app
    app = create_app()
    return app, TestClient(app, base_url=BASE, client=("127.0.0.1", 50000), raise_server_exceptions=False)   # V2-SEC-04: «testclient» solo vale con ENVIRONMENT=test


def test_produccion_no_da_cors_ni_token_a_un_origen_de_desarrollo(tmp_path, monkeypatch):
    app, c = _app(tmp_path, monkeypatch, "production")
    tok = app.state.session_token
    r = c.get("/", headers={"Origin": "http://localhost:5173", "Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "cors"})
    assert "access-control-allow-origin" not in r.headers
    assert tok not in r.text                                     # una petición fetch de otro sitio no recibe el token
    r = c.get("/", headers={"Origin": "http://localhost:5173"})  # cliente sin Sec-Fetch-*: tampoco hay CORS que deje leerlo
    assert "access-control-allow-origin" not in r.headers


def test_la_propia_ventana_sigue_recibiendo_el_token(tmp_path, monkeypatch):
    app, c = _app(tmp_path, monkeypatch, "production")
    tok = app.state.session_token
    for cab in ({}, {"Sec-Fetch-Site": "none", "Sec-Fetch-Mode": "navigate"}, {"Sec-Fetch-Site": "same-origin", "Sec-Fetch-Mode": "navigate"},
                {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "document"}):
        r = c.get("/", headers=cab)                              # navegar a la app (aunque venga del splash) no permite LEER la respuesta desde fuera
        assert tok in r.text, cab
        assert r.headers["cross-origin-resource-policy"] == "same-origin"


@pytest.mark.parametrize("entorno,permitido", [("production", False), ("test", False), ("development", True)])
def test_los_origenes_de_desarrollo_solo_valen_en_desarrollo(tmp_path, monkeypatch, entorno, permitido):
    app, c = _app(tmp_path, monkeypatch, entorno)
    r = c.put("/api/uistate/zz", json={"value": 1}, headers={"Origin": "http://localhost:5173", "X-Andromeda-Token": app.state.session_token})
    rechazado_por_origen = r.status_code == 403 and "Origen" in r.text
    assert rechazado_por_origen is (not permitido), (r.status_code, r.text[:120])


@pytest.mark.parametrize("ruta", ["/docs", "/redoc", "/openapi.json"])
def test_documentacion_de_la_api_cerrada_fuera_de_desarrollo(tmp_path, monkeypatch, ruta):
    _, c = _app(tmp_path, monkeypatch, "production")
    assert c.get(ruta).status_code == 404
    _, c = _app(tmp_path, monkeypatch, "development")
    assert c.get(ruta).status_code == 200


def test_cabeceras_de_seguridad_unicas_tambien_en_los_rechazos(tmp_path, monkeypatch):
    app, c = _app(tmp_path, monkeypatch, "production")
    esperadas = {"x-content-type-options": "nosniff", "x-frame-options": "DENY", "referrer-policy": "no-referrer",
                 "cross-origin-resource-policy": "same-origin"}
    rechazo = c.put("/api/uistate/zz", json={"value": 1}, headers={"X-Andromeda-Token": "incorrecto"})     # lo corta el guardián CSRF
    assert rechazo.status_code == 403
    normal = c.get("/", headers={})
    for r in (rechazo, normal):
        for k, v in esperadas.items():
            assert r.headers.get_list(k) == [v], (k, r.headers.get_list(k))
    from app import middleware, middleware_security
    import inspect
    assert "X-Frame-Options" not in inspect.getsource(middleware)              # una sola definición
    assert inspect.getsource(middleware_security).count('"Referrer-Policy"') == 1


def test_origen_extra_configurado_a_proposito_si_recibe_cors(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_ENVIRONMENT", "production")
    app, _ = _app(tmp_path, monkeypatch, "production")
    monkeypatch.setenv("ANDROMEDA_ALLOWED_ORIGINS", "https://mi-proxy.ejemplo")
    from app import create_app
    c = TestClient(create_app(), base_url=BASE, raise_server_exceptions=False)
    r = c.get("/", headers={"Origin": "https://mi-proxy.ejemplo"})
    assert r.headers.get("access-control-allow-origin") == "https://mi-proxy.ejemplo"
