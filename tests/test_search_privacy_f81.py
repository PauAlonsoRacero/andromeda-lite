"""F81 — Privacidad de la búsqueda: sin instancias públicas de terceros por defecto."""
import asyncio
import inspect
import re
from pathlib import Path

import pytest

from app.core import web_search

ROOT = Path(__file__).resolve().parent.parent
PUBLICAS = ("searx.be", "search.inetol.net", "priv.au", "searxng.site")


def test_no_hay_instancias_publicas_en_el_codigo():
    src = inspect.getsource(web_search)
    for host in PUBLICAS:
        assert host not in src, f"instancia pública de terceros fijada en el código: {host}"
    assert not hasattr(web_search, "_SEARXNG_PUBLIC")
    assert not hasattr(web_search, "_PAUSA_SEARXNG_S")


def test_sin_url_propia_no_hay_instancias(monkeypatch):
    monkeypatch.delenv("ANDROMEDA_SEARXNG_URL", raising=False)
    assert web_search._searxng_instances() == []


def test_con_url_propia_solo_se_usa_esa(monkeypatch):
    monkeypatch.setenv("ANDROMEDA_SEARXNG_URL", "http://localhost:8888/")
    assert web_search._searxng_instances() == ["http://localhost:8888"]


def test_sin_url_propia_searxng_no_hace_ninguna_peticion(monkeypatch):
    monkeypatch.delenv("ANDROMEDA_SEARXNG_URL", raising=False)
    import httpx

    peticiones = []

    async def espia(self, url, *a, **k):
        peticiones.append(str(url))
        raise httpx.ConnectError("bloqueado en el test")

    monkeypatch.setattr(httpx.AsyncClient, "get", espia)
    with pytest.raises(RuntimeError):
        asyncio.run(web_search._search_searxng("consulta privada", 3, 1.0))
    assert peticiones == [], f"SearXNG tocó la red sin instancia propia: {peticiones}"


def test_search_web_omite_searxng_si_no_esta_configurado(monkeypatch):
    monkeypatch.delenv("ANDROMEDA_SEARXNG_URL", raising=False)
    llamadas = []

    async def searx(q, n, t):
        llamadas.append("searxng")
        return []

    async def ddg(q, n, t):
        llamadas.append("ddg")
        return [{"title": "T", "snippet": "S", "url": "https://x"}]

    monkeypatch.setattr(web_search, "_search_searxng", searx)
    monkeypatch.setattr(web_search, "_search_ddg_lite", ddg)
    monkeypatch.setattr(web_search, "_ultimo_motor_ok", None)
    assert asyncio.run(web_search.search_web("hola"))
    assert llamadas == ["ddg"]


def test_si_todos_los_proveedores_fallan_devuelve_vacio(monkeypatch):
    monkeypatch.delenv("ANDROMEDA_SEARXNG_URL", raising=False)

    async def falla(q, n, t):
        raise RuntimeError("sin red")

    for nombre in ("_search_ddg_lite", "_search_ddg_html", "_search_wikipedia"):
        monkeypatch.setattr(web_search, nombre, falla)
    monkeypatch.setattr(web_search, "_ultimo_motor_ok", None)
    assert asyncio.run(web_search.search_web("hola")) == []


def test_endpoint_informa_de_los_servicios(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    monkeypatch.delenv("ANDROMEDA_SEARXNG_URL", raising=False)
    from fastapi.testclient import TestClient
    from app import create_app
    with TestClient(create_app()) as c:
        info = c.get("/api/settings/web-search-info").json()
        assert {s["host"] for s in info["services"]} >= {"duckduckgo.com", "wikipedia.org"}
        assert not any(h in str(info) for h in PUBLICAS)
        assert "searxng_public_fallbacks" not in info
        assert "public_fallbacks" not in c.get("/api/settings/searxng").json()


def test_security_md_frase_exacta_y_canal_de_aviso():
    texto = (ROOT / "SECURITY.md").read_text(encoding="utf-8")
    assert "No data leaves your machine" not in texto
    for frase in (
        "Andromeda funciona sin conexión.",
        "la consulta (solo ese texto) se envía al proveedor que elijas en Ajustes",
        "Si abres una página con `fetch_url`, se descarga desde tu equipo.",
        'El modo "Sin red" las apaga todas.',
    ):
        assert frase in texto, f"falta en SECURITY.md: {frase!r}"
