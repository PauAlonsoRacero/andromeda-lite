"""§4.23-2 / F80 / F90 / F91 — proveedores de búsqueda elegidos en Ajustes y consentimiento previo."""
import asyncio

import pytest

from app.core import search_settings as ss
from app.core import web_search
from app.core.netpolicy import policy


@pytest.fixture(autouse=True)
def _aislado(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ANDROMEDA_SEARCH_CONSENT_ASSUME", "0")
    monkeypatch.delenv("ANDROMEDA_SEARXNG_URL", raising=False)
    policy.set_offline(None)
    policy.clear()
    from app.mcp import secrets_store
    secrets_store.init(tmp_path)
    web_search._ultimo_motor_ok = None
    yield
    policy.set_offline(None)
    policy.clear()


def run(c):
    return asyncio.run(c)


def test_por_defecto_sin_consentimiento_ni_searxng_publico():
    assert not ss.consented() and ss.load()["providers"] == ["duckduckgo", "wikipedia"]
    assert ss.enabled_engines() == {"duckduckgo-html", "duckduckgo-lite", "wikipedia"}
    import inspect
    src = inspect.getsource(web_search)
    for publica in ("searx.be", "searx.tiekoetter", "priv.au", "paulgo.io", "searx.work"):
        assert publica not in src


def test_aviso_muestra_los_hosts_y_aclara_que_no_va_la_conversacion():
    d = ss.disclosure()
    assert "html.duckduckgo.com" in d["hosts"] and "wikipedia.org" in d["hosts"]
    assert "sin tu conversación ni tu memoria" in d["text"] and "saldrá a:" in d["text"]
    assert "api.search.brave.com" in ss.disclosure(["brave"])["hosts"]


def test_aceptar_guarda_y_revocar_quita():
    ss.give_consent(["wikipedia"])
    assert ss.consented() and ss.load()["providers"] == ["wikipedia"] and ss.enabled_engines() == {"wikipedia"}
    ss.revoke()
    assert not ss.consented() and ss.load()["providers"] == ["wikipedia"]


def test_validaciones_de_proveedores():
    with pytest.raises(ValueError, match="desconocido"):
        ss.give_consent(["google"])
    with pytest.raises(ValueError, match="instancia"):
        ss.give_consent(["searxng"])
    with pytest.raises(ValueError, match="clave"):
        ss.give_consent(["brave"])
    ss.give_consent(["searxng"], "http://localhost:8888/")
    assert ss.searxng_url() == "http://localhost:8888" and "searxng" in ss.enabled_engines()


def test_solo_se_consultan_los_motores_elegidos(monkeypatch):
    llamados = []

    async def motor(nombre, query, n, t):
        llamados.append(nombre)
        return [{"title": nombre, "snippet": "", "url": f"https://{nombre}.example.com/"}]
    for n, attr in (("ddg-html", "_search_ddg_html"), ("ddg-lite", "_search_ddg_lite"), ("wiki", "_search_wikipedia")):
        monkeypatch.setattr(web_search, attr, lambda q, m, t, n=n: motor(n, q, m, t))
    ss.give_consent(["wikipedia"])
    r = run(web_search.search_web("audi tt mk1"))
    assert llamados == ["wiki"] and r[0]["title"] == "wiki"
    assert [e["host"] for e in policy.log()] == ["es.wikipedia.org"]


def test_brave_usa_la_clave_del_usuario(monkeypatch):
    import httpx

    from app.mcp import secrets_store
    secrets_store.set_key(ss.BRAVE_KEY, "clave-de-pau")
    visto = {}

    def h(req):
        visto["token"] = req.headers["x-subscription-token"]
        visto["q"] = req.url.params["q"]
        return httpx.Response(200, json={"web": {"results": [{"title": "T", "url": "https://a.com", "description": "<b>D</b>"}]}})
    real = httpx.AsyncClient
    monkeypatch.setattr(web_search.httpx, "AsyncClient", lambda **k: real(**{**k, "transport": httpx.MockTransport(h)}))
    ss.give_consent(["brave"])
    r = run(web_search.search_web("audi tt"))
    assert r == [{"title": "T", "snippet": "D", "url": "https://a.com"}] and visto == {"token": "clave-de-pau", "q": "audi tt"}


def test_si_todos_fallan_devuelve_vacio_sin_inventar(monkeypatch):
    async def falla(*a, **k):
        raise RuntimeError("HTTP 403")
    for attr in ("_search_ddg_html", "_search_ddg_lite", "_search_wikipedia"):
        monkeypatch.setattr(web_search, attr, falla)
    ss.give_consent(["duckduckgo", "wikipedia"])
    assert run(web_search.search_web("lo que sea")) == []


def test_el_chat_no_busca_sin_consentimiento_y_avisa(monkeypatch, tmp_path):
    from types import SimpleNamespace

    from app.core import prompt_builder as pb
    llamadas = []

    async def buscar(*a, **k):
        llamadas.append(1)
        return [{"title": "x", "snippet": "y", "url": "https://x.com"}]
    monkeypatch.setattr(web_search, "search_web", buscar)
    monkeypatch.setattr(web_search, "needs_web_search", lambda p: True)
    settings = SimpleNamespace(memory_db_path=str(tmp_path / "memory.db"))
    prompt = "busca en internet el precio del audi tt"
    parts = pb.PromptParts()
    run(pb.add_web_context(parts, prompt=prompt, settings=settings, incognito=False))
    assert llamadas == [] and "Búsqueda web" in parts.notice and not parts.web
    ss.give_consent(["wikipedia"])
    parts = pb.PromptParts()
    run(pb.add_web_context(parts, prompt=prompt, settings=settings, incognito=False))
    assert llamadas == [1] and parts.web


def test_api_ajustes_consentimiento_y_prueba(tmp_path, monkeypatch):
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    from fastapi.testclient import TestClient

    from app import create_app
    with TestClient(create_app()) as c:
        s = c.get("/api/search/settings").json()
        assert s["consented"] is False and s["providers_available"]["brave"]["configured"] is False
        r = c.put("/api/search/settings", json={"providers": ["wikipedia", "duckduckgo"]}).json()
        assert r["success"] is False and r["needs_consent"] and "saldrá a:" in r["disclosure"]["text"]
        assert c.get("/api/search/settings").json()["consented"] is False                  # sin accept no se guarda nada
        assert c.put("/api/search/settings", json={"providers": ["brave"], "accept": True}).status_code == 400
        assert c.put("/api/search/settings", json={"providers": ["brave"], "brave_key": "k", "accept": True}).json()["success"]
        s = c.get("/api/search/settings").json()
        assert s["consented"] and s["providers_available"]["brave"]["configured"] and "brave_key" not in s
        assert c.put("/api/search/settings", json={"providers": ["nope"], "accept": True}).status_code == 400
        assert c.get("/api/search/disclosure", params={"providers": "wikipedia"}).json()["hosts"] == ["wikipedia.org"]
        assert c.get("/api/search/disclosure", params={"providers": "x"}).status_code == 400
        assert c.delete("/api/search/consent").status_code == 200 and c.get("/api/search/settings").json()["consented"] is False
        policy.set_offline(True)
        t = c.post("/api/search/test", json={"providers": ["wikipedia"]}).json()["results"]
        assert t["wikipedia"]["ok"] is False and "Sin red" in t["wikipedia"]["error"]
