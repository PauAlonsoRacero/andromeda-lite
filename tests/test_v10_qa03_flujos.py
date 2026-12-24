"""QA-03 — flujos funcionales de la Prueba (selftest_v10): cada uno comprueba el resultado real y limpia sus datos."""
import asyncio
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]


class _AsyncSobreTestClient:
    """Los flujos esperan un cliente httpx asíncrono; aquí se ejecutan contra el TestClient (app con lifespan)."""

    def __init__(self, c):
        self.c = c

    async def request(self, method, path, json=None, params=None, timeout=None):
        return self.c.request(method, path, json=json, params=params)


class _Run:
    scope = "completa"


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws"))
    monkeypatch.delenv("ANDROMEDA_MEMORY_DB_PATH", raising=False)
    from app import create_app
    from app.observability.selftest_steps import Ctx
    with TestClient(create_app()) as c:
        x = Ctx(_Run(), _AsyncSobreTestClient(c), "http://testserver")
        x.active = "zz-modelo-inexistente"
        yield x, tmp_path / "data"


def _ok(trace):
    r = trace.result()
    assert r["status"] == "ok", r["detail"]
    return r


@pytest.mark.parametrize("nombre", ["importador", "estado_interfaz", "copias", "plugins_kv_cli", "trazas"])
def test_flujo_pasa_y_no_deja_datos_de_prueba(ctx, nombre):
    from app.observability import selftest_v10 as f
    x, data = ctx
    _ok(asyncio.run(getattr(f, nombre)(x)))
    restos = [p for p in data.rglob("*") if p.is_file() and "zzselftest" in p.name]
    assert not restos, restos
    if nombre == "copias":
        assert not [p for p in data.rglob("andromeda-backup*") if p.is_file()], "la copia de prueba no se borró"


def test_la_prueba_ejecuta_los_flujos_nuevos():
    src = (ROOT / "backend/app/diagnostics/selftest_flow.py").read_text(encoding="utf-8")
    assert "feat10.todo(x)" in src


def test_cada_flujo_critico_tiene_prueba_identificable():
    from app.observability import selftest_v10 as f
    assert {fn.__name__ for _, _, fn, _ in f.CATALOGO} == {"importador", "estado_interfaz", "copias", "plugins_kv_cli", "trazas"}
