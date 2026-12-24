"""CORE-06 (Plan Maestro v10): una sola instancia de Settings y errores sin detalles internos."""
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

RAIZ = Path(__file__).resolve().parents[1]


def test_una_sola_instancia_de_settings(tmp_path, monkeypatch):
    from app import config, create_app
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    with TestClient(create_app()) as c:
        st = c.app.state.settings
        assert config.current() is st                                     # el módulo y app.state ven la misma
        assert config.settings.memory_db_path == st.memory_db_path
        st.memory_db_path = str(tmp_path / "otra.db")
        assert config.settings.memory_db_path == str(tmp_path / "otra.db")


def _app_con_fallos():
    from app.core.errors import ErrorScrubMiddleware, public_error
    from app.middleware import RequestIDMiddleware
    app = FastAPI()
    casa = str(Path.home())

    @app.get("/a_mano")
    async def a_mano():
        try:
            open(f"{casa}/no/existe/secreto.txt", encoding="utf-8")
        except Exception as exc:                                          # noqa: BLE001
            return JSONResponse(status_code=500, content={"error": str(exc), "trace": "Traceback (most recent call last):\n  File \"/x/y.py\", line 3"})

    @app.get("/formato")
    async def formato():
        return public_error(RuntimeError(f"fallo en {casa}/secreto"), status=500)

    @app.get("/validacion")
    async def validacion():
        return JSONResponse(status_code=400, content={"error": "el nombre no puede estar vacío"})

    @app.get("/explota")
    async def explota():
        raise RuntimeError(f"boom en {casa}/interno.py")

    @app.exception_handler(Exception)
    async def _h(request, exc):
        return public_error(exc, request=request)
    app.add_middleware(RequestIDMiddleware)
    app.add_middleware(ErrorScrubMiddleware)
    return app, casa


def test_ningun_5xx_devuelve_trazas_ni_rutas_internas():
    app, casa = _app_con_fallos()
    c = TestClient(app, raise_server_exceptions=False)
    for ruta in ("/a_mano", "/formato", "/explota"):
        r = c.get(ruta)
        assert r.status_code == 500, ruta
        texto = r.text
        assert casa not in texto and "Traceback" not in texto and "line 3" not in texto, (ruta, texto)
        assert r.json()["request_id"], ruta


def test_formato_unico_con_clave_y_mismo_request_id():
    app, _ = _app_con_fallos()
    c = TestClient(app, raise_server_exceptions=False)
    r = c.get("/formato", headers={"X-Request-ID": "abc12345"})
    d = r.json()
    assert d["error"] is True and d["error_key"] == "err.internal" and d["request_id"] == "abc12345"
    assert r.headers["x-request-id"] == "abc12345"


def test_los_4xx_de_validacion_no_se_tocan():
    app, _ = _app_con_fallos()
    r = TestClient(app).get("/validacion")
    assert r.status_code == 400 and r.json() == {"error": "el nombre no puede estar vacío"}


def test_las_rutas_ya_no_devuelven_str_exc_en_5xx():
    import re
    pat = re.compile(r'status_code=5\d\d[^\n]*"error": str\((exc|e)\)|"error": str\((exc|e)\)\}, status_code=5\d\d')
    malos = [f"{f.name}:{n}" for f in (RAIZ / "backend/app/routes").glob("*.py")
             for n, l in enumerate(f.read_text(encoding="utf-8").splitlines(), 1) if pat.search(l)]
    assert malos == []


@pytest.mark.asyncio
async def test_error_real_de_una_ruta_sale_limpio(app_client, monkeypatch):
    from app.hardware import detector as health
    casa = str(Path.home())

    class _HD:
        def live_usage(self):
            raise RuntimeError(f"no se pudo leer {casa}/.config/x")
    monkeypatch.setattr(health, "HardwareDetector", _HD)
    r = await app_client.get("/api/health/hardware/live")
    assert r.status_code == 500 and casa not in r.text and r.json()["error_key"] == "err.internal"
