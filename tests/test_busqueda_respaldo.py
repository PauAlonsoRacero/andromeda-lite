"""Bing/Mojeek como respaldo y pausa de un buscador que te bloquea (DuckDuckGo devolvía 202)."""
import asyncio

from app.core import web_search

BING = '<ol><li class="b_algo"><h2><a href="https://a.example/x">Audi TT <b>MK3</b></a></h2><p>Desde 25.000 €</p></li></ol>'
MOJEEK = '<ul><li class="r1"><h2><a href="https://m.example/y" class="title">Otro anuncio</a></h2><p class="s">Precio 22.000 €</p></li></ul>'


def test_parsers():
    b = web_search._parse_bing(BING, 5)
    assert b and b[0]["url"] == "https://a.example/x" and "MK3" in b[0]["title"] and "25.000" in b[0]["snippet"]
    m = web_search._parse_mojeek(MOJEEK, 5)
    assert m and m[0]["url"] == "https://m.example/y" and "22.000" in m[0]["snippet"]


def test_202_pausa_el_buscador_y_se_usa_el_siguiente(monkeypatch):
    monkeypatch.delenv("ANDROMEDA_SEARXNG_URL", raising=False)
    monkeypatch.setattr(web_search, "_ultimo_motor_ok", None)
    from app.core import search_settings
    monkeypatch.setattr(search_settings, "enabled_engines", lambda: {"duckduckgo-lite", "duckduckgo-html", "bing", "mojeek", "wikipedia"})
    llamadas = []

    async def ddg(q, n, t):
        llamadas.append("ddg")
        raise RuntimeError("HTTP 202")

    async def bing(q, n, t):
        llamadas.append("bing")
        return [{"title": "T", "snippet": "S", "url": "https://x"}]

    async def nada(q, n, t):
        return []
    for n in ("_search_ddg_html", "_search_mojeek", "_search_wikipedia"):
        monkeypatch.setattr(web_search, n, nada)
    monkeypatch.setattr(web_search, "_search_ddg_lite", ddg)
    monkeypatch.setattr(web_search, "_search_bing", bing)
    assert asyncio.run(web_search.search_web("hola"))
    assert "duckduckgo-lite" in web_search._bloqueado_hasta
    llamadas.clear()
    monkeypatch.setattr(web_search, "_ultimo_motor_ok", None)
    assert asyncio.run(web_search.search_web("otra"))
    assert llamadas == ["bing"]                      # DuckDuckGo en pausa: ni se intenta
