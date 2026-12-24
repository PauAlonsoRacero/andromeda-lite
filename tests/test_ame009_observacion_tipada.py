"""AME-009: observación tipada de /api/ps (available/status/reason), caché por endpoint+modelo, estados."""
import asyncio

from app.inference import ollama_http
from app.inference import single_model as sm


def _servidor(monkeypatch, respuestas):
    """respuestas: dict base → (status, json|Exception)."""
    posts = []

    class R:
        def __init__(self, st, js): self.status_code, self._j = st, js
        def json(self): return self._j

    class C:
        async def get(self, url, timeout=None):
            base = url.rsplit("/api/ps", 1)[0]
            st, js = respuestas[base]
            if isinstance(js, Exception):
                raise js
            return R(st, js)

        async def post(self, url, json=None, timeout=None):
            posts.append((url, json))
            return R(200, {})

    class S:
        async def __aenter__(self): return C()
        async def __aexit__(self, *a): return False
    monkeypatch.setattr(ollama_http, "session", lambda: S())
    monkeypatch.setenv("ANDROMEDA_SINGLE_MODEL", "1")
    monkeypatch.setattr(sm, "VERIFY_WAIT_S", 0)
    sm._last_ok.clear(); sm._states.clear(); sm.reset_failures()
    return posts


def test_loaded_distingue_vacio_de_no_disponible(monkeypatch):
    _servidor(monkeypatch, {"http://a": (200, {"models": []}), "http://b": (500, {}), "http://c": (200, ConnectionError("x"))})
    ok = asyncio.run(sm.loaded("http://a"))
    assert ok["available"] is True and ok["llms"] == [] and ok["status"] == 200
    mal = asyncio.run(sm.loaded("http://b"))
    assert mal["available"] is False and mal["status"] == 500 and "500" in mal["reason"]
    red = asyncio.run(sm.loaded("http://c"))
    assert red["available"] is False and "ConnectionError" in red["reason"]


def test_still_loaded_no_interpreta_error_como_descargado(monkeypatch):
    _servidor(monkeypatch, {"http://b": (503, {})})
    assert asyncio.run(sm._residency("http://b", "m")) == "unknown"
    assert asyncio.run(sm._still_loaded("http://b", "m")) is True


def test_ensure_sin_observacion_no_cachea_ni_afirma_descarga(monkeypatch):
    posts = _servidor(monkeypatch, {"http://b": (500, {})})
    assert asyncio.run(sm.ensure("http://b", "m", force=True)) == []
    assert sm._last_ok == {} and posts == []
    assert sm.model_state("http://b", "m") == "unknown"
    assert sm.failure_stats()["count"] == 1 and sm.failure_stats()["last"]["donde"] == "observacion"


def test_cache_por_endpoint_y_modelo_y_estados(monkeypatch):
    _servidor(monkeypatch, {"http://a": (200, {"models": [{"name": "m:latest"}]}), "http://b": (200, {"models": []})})
    asyncio.run(sm.ensure("http://a", "m"))
    assert sm.model_state("http://a", "m") == "resident" and sm.model_state("http://b", "m") == "unknown"
    asyncio.run(sm.ensure("http://b", "m"))                         # mismo modelo, otro endpoint: NO lo salta la caché de a
    assert set(sm._last_ok) == {("http://a", "m"), ("http://b", "m")}
    assert sm.model_state("http://b", "m") == "desired"
    asyncio.run(sm.ensure("http://a", "otro"))                      # cambiar de modelo en a no invalida lo de b
    assert ("http://b", "m") in sm._last_ok and ("http://a", "m") not in sm._last_ok
