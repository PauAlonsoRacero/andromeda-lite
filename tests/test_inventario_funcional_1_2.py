"""Auditoría funcional 1.2 (1-dic): defectos reales encontrados al recorrer la API con entradas hostiles."""
import pytest
from fastapi.testclient import TestClient

from app import create_app


@pytest.fixture
def cli(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "d"))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws"))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    with TestClient(create_app(), raise_server_exceptions=False) as c:
        yield c


@pytest.mark.parametrize("body", [{"content": 123}, {"content": None}, {"content": ["a"]}, {"content": "x", "source": 5}, [1]])
def test_memoria_rechaza_tipos_invalidos_sin_500(cli, body):
    r = cli.post("/api/memory", json=body)
    assert r.status_code == 400, r.text
    assert r.json()["error_key"] == "err.invalid_input"


def test_memoria_rechaza_contenido_enorme(cli):
    r = cli.post("/api/memory", json={"content": "y" * 20_001})
    assert r.status_code == 413 and r.json()["error_key"] == "err.too_large"


def test_memoria_vacia_y_normal(cli):
    r = cli.post("/api/memory", json={"content": "  "})
    assert r.status_code == 400 and r.json()["error_key"] == "err.content_required"
    assert cli.post("/api/memory", json={"content": "Trabajo en Badalona"}).status_code == 200


@pytest.mark.parametrize("ruta", ["/api/ab", "/api/chat/prompts", "/api/context/index", "/api/documents/generate", "/api/diagnostics/selftest/save"])
@pytest.mark.parametrize("body", [[1], {"content": 123, "name": 5, "title": 5, "path": 5, "prompt": 5, "text": 5}])
def test_cuerpo_de_tipo_erroneo_es_400_no_500(cli, ruta, body):
    r = cli.post(ruta, json=body)
    assert r.status_code < 500, (ruta, r.status_code, r.text[:200])


def test_error_interno_real_sigue_siendo_500():
    from app.core.errors import public_error
    class R:  # noqa: D401
        method = "POST"
    assert public_error(ValueError("x"), request=R()).status_code == 500
    assert public_error(AttributeError("'list' object has no attribute 'get'"), request=R()).status_code == 400
    class G:
        method = "GET"
    assert public_error(AttributeError("'list' object has no attribute 'get'"), request=G()).status_code == 500


def test_biblioteca_de_prompts_sin_tabla_previa(cli):
    assert cli.delete("/api/chat/prompts/no-existe").status_code == 200       # idempotente, antes 500 (sin tabla)
    r = cli.post("/api/chat/prompts/no-existe/use")
    assert r.status_code == 404 and r.json()["error_key"] == "err.not_found"
    pid = cli.post("/api/chat/prompts", json={"title": "t", "content": "hola"}).json()["id"]
    assert cli.post(f"/api/chat/prompts/{pid}/use").status_code == 200
    assert cli.post("/api/chat/prompts", json={"title": 5, "content": "x"}).status_code == 400
