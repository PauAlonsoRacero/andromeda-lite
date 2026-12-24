"""UI7-WEB: la lectura de un enlace no debe tumbar el chat cuando trafilatura no trae settings.cfg (caso del .app)."""
import asyncio
import configparser

import pytest

from app.core import safe_fetch, web_search

HTML = (b"<html><head><title>Portfolio de prueba</title></head><body><nav>menu</nav><main><h1>Hola</h1>"
        + b"<p>" + b"Texto principal de la pagina de ejemplo con suficiente longitud. " * 20 + b"</p></main></body></html>")


def test_extraer_texto_sin_settings_cfg(monkeypatch):
    trafilatura = pytest.importorskip("trafilatura")
    from trafilatura.settings import DEFAULT_CONFIG
    copia = dict(DEFAULT_CONFIG["DEFAULT"])
    try:
        for k in list(copia):                              # lo que queda cuando el .app no lleva settings.cfg
            DEFAULT_CONFIG.remove_option("DEFAULT", k)
        with pytest.raises(configparser.NoOptionError):    # reproduce el fallo del diagnóstico 9
            trafilatura.extract(HTML, config=DEFAULT_CONFIG)
        out = safe_fetch.extraer_texto(HTML, "https://example.org/")
        assert out["ok"] and "Texto principal" in out["text"]
    finally:
        for k, v in copia.items():
            DEFAULT_CONFIG["DEFAULT"][k] = v


def test_fetch_url_sobrevive_a_un_extractor_roto(monkeypatch):
    async def fake_fetch(url, **_):
        return {"url": url, "status": 200, "content_type": "text/html", "body": HTML, "encoding": "utf-8"}

    def roto(*a, **k):
        raise configparser.NoOptionError("min_extracted_size", "DEFAULT")

    monkeypatch.setattr(safe_fetch, "fetch", fake_fetch)
    monkeypatch.setattr(safe_fetch, "extraer_texto", roto)
    monkeypatch.setattr(web_search, "is_offline", lambda: False, raising=False)
    page = asyncio.run(web_search.fetch_url("https://example.org/"))
    assert page and "Texto principal" in page["text"] and page["title"] == "Portfolio de prueba"
