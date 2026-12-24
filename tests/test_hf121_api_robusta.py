"""HF121-01/02/03: la API responde 4xx (no 500) a cuerpos rotos y a valores imposibles, y la búsqueda del historial funciona."""
import json
import os

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

ENORME = "9" * 60


@pytest.fixture(scope="module")
def c(tmp_path_factory):
    from app import create_app
    antes = os.environ.get("ANDROMEDA_DATA_DIR")
    os.environ["ANDROMEDA_DATA_DIR"] = str(tmp_path_factory.mktemp("hf121"))
    try:
        with TestClient(create_app(), raise_server_exceptions=False,
                        headers={"X-Andromeda-Token": os.environ.get("ANDROMEDA_SESSION_TOKEN", "")}) as cli:
            yield cli
    finally:
        if antes is None:
            os.environ.pop("ANDROMEDA_DATA_DIR", None)
        else:
            os.environ["ANDROMEDA_DATA_DIR"] = antes


@pytest.mark.parametrize("ruta", ["/api/system/open-url", "/api/browser/check", "/api/files/write", "/api/files/mkdir",
                                  "/api/routing/feedback", "/api/models/auto-classify", "/api/memory/import"])
@pytest.mark.parametrize("cuerpo", [b"{", b"", b"\xff\xfe"])
def test_un_cuerpo_que_no_es_json_es_400(c, ruta, cuerpo):
    r = c.post(ruta, content=cuerpo, headers={"content-type": "application/json"})
    assert r.status_code == 400, r.text
    assert r.json()["error_key"] == "err.invalid_input"


def test_un_json_interno_corrupto_sigue_siendo_500():
    from app.security.errors import public_error
    app = FastAPI()

    @app.exception_handler(Exception)
    async def _h(request, exc):
        return public_error(exc, request=request)

    @app.post("/interno")
    async def interno(request: Request):
        await request.json()
        return json.loads("{corrupto")
    r = TestClient(app, raise_server_exceptions=False).post("/interno", json={})
    assert r.status_code == 500 and r.json()["error_key"] == "err.internal"


@pytest.mark.parametrize("metodo,ruta,cuerpo", [
    ("GET", f"/api/files/checkpoints/{ENORME}", None),
    ("GET", "/api/files/versions/diff?a=%00&b=%00", None),
    ("GET", "/api/files/view/" + "9" * 400, None),
    ("GET", "/api/coordinator/tasks/x/changes", None),
    ("POST", f"/api/memory/log/{ENORME}/undo", {}),
    ("POST", "/api/files/restore", {"trash_id": None}),
    ("POST", "/api/files/restore", {"trash_id": ["x"]}),
    ("POST", "/api/workflows/simulate", {"id": 7}),
    ("POST", "/api/routing/feedback", {"prompt": "x", "score": "x"}),
    ("POST", "/api/models/auto-classify", {"params_b": "siete"}),
    ("POST", "/api/models/unload", {"models": True}),
    ("POST", "/api/vision/describe", []),
    ("POST", "/api/adr/generate", {"decision": "usar SQLite", "options": True}),
    ("POST", "/api/adr/generate", {"decision": "usar SQLite", "number": "3"}),
    ("POST", "/api/memory/import", {"text": 7}),
    ("POST", "/api/files/write", {"path": "a.txt", "content": 7}),
    ("POST", "/api/agent/compact", {"model": "m", "messages": [], "ollama_url": ["x"]}),
    ("PUT", "/api/projects/x", {"changes": ["x"], "revision": ["x"]}),
])
def test_un_valor_imposible_es_un_error_del_cliente(c, metodo, ruta, cuerpo):
    r = c.request(metodo, ruta, json=cuerpo) if cuerpo is not None else c.request(metodo, ruta)
    assert 400 <= r.status_code < 500, r.text


def test_crear_una_carpeta_donde_hay_un_archivo_lo_explica(c):
    assert c.post("/api/files/write", json={"path": "hf121.txt", "content": "a"}).status_code == 200
    r = c.post("/api/files/mkdir", json={"path": "hf121.txt"})
    assert r.status_code == 400 and "archivo" in r.json()["error"]


def test_auto_classify_sin_tamano_no_falla(c):
    assert c.post("/api/models/auto-classify", json={"model_name": None, "params_b": None}).status_code == 200


def test_la_busqueda_del_historial_encuentra(c):
    import asyncio

    from app.models.schemas import TraceRecord
    asyncio.run(c.app.state.store.save(TraceRecord(request_id="hf121", strategy_effective="hf121_directa")))
    r = c.get("/api/chat/history/search", params={"q": "HF121_directa"})
    assert r.status_code == 200, r.text
    assert [x["request_id"] for x in r.json()["results"]] == ["hf121"]
