"""13-dic: /api/health no marca «degradado» (503) si no hay IA activa pero el chat usa la general con los modelos instalados.
El informe de diagnóstico de Pau mostró 74 respuestas 503 en 24 h con la app funcionando."""
import pytest
from fastapi.testclient import TestClient

TOK = "t-health"
H = {"X-Andromeda-Token": TOK}


class FakeOllama:
    """Ollama mínimo: /api/tags con cuatro modelos, /api/version y /api/ps."""

    def __init__(self):
        import http.server
        import json
        import threading

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                body = {"/api/tags": {"models": [{"name": n, "size": 1} for n in ("a:1b", "b:3b", "c:8b", "nomic-embed-text:latest")]},
                        "/api/version": {"version": "0.40.0"}, "/api/ps": {"models": []}}.get(self.path)
                data = json.dumps(body or {}).encode()
                self.send_response(200 if body else 404)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def stop(self):
        self.srv.shutdown()


@pytest.fixture
def app_client(tmp_path, monkeypatch):
    fo = FakeOllama()
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ANDROMEDA_SESSION_TOKEN", TOK)
    monkeypatch.setenv("ANDROMEDA_OLLAMA_BASE_URL", fo.url)
    from app import create_app
    with TestClient(create_app(), base_url="http://127.0.0.1", client=("127.0.0.1", 5)) as c:
        yield c
    fo.stop()


def _sin_activas(c, monkeypatch, reserva):
    reg = c.app.state.registry
    real = reg.get_status_summary
    monkeypatch.setattr(reg, "get_status_summary", lambda: {**real(), "active": 0})
    monkeypatch.setattr(reg, "fallback_specialists", lambda tier: reserva)


def test_sin_ia_activa_pero_con_reserva_es_ok(app_client, monkeypatch):
    _sin_activas(app_client, monkeypatch, [object()])
    r = app_client.get("/api/health", headers=H)
    assert r.status_code == 200 and r.json()["status"] == "ok" and r.json()["fallback_active"] == 1


def test_sin_ningun_modelo_sigue_degradado_con_pista_util(app_client, monkeypatch):
    _sin_activas(app_client, monkeypatch, [])
    r = app_client.get("/api/health", headers=H)
    assert r.status_code == 503 and r.json()["status"] == "degraded"
    assert "specialists.yaml" not in r.json()["hint"] and "Modelos de IA" in r.json()["hint"]


def test_salud_reutiliza_la_lista_de_modelos_unos_segundos(app_client, monkeypatch):
    from app.routes import health
    health._TAGS_CACHE.clear()
    import httpx
    llamadas = []
    real_get = httpx.AsyncClient.get

    async def contar(self, url, *a, **k):
        if str(url).endswith("/api/tags"):
            llamadas.append(url)
        return await real_get(self, url, *a, **k)
    monkeypatch.setattr(httpx.AsyncClient, "get", contar)
    for _ in range(3):
        assert app_client.get("/api/health", headers=H).json()["ollama"]["models_available"] == 4
    assert len(llamadas) <= 1
    monkeypatch.setattr(health, "TAGS_TTL_S", 0.0)
    app_client.get("/api/health", headers=H)
    assert len(llamadas) >= 1
