"""UX-004: Personalizar → Descubrir. API `/api/customize/discover` y `/api/customize/list` llamadas por HTTP de verdad."""
import datetime as dt

from tests.test_agent_loop import _client


def test_discover_skills_y_plugins_por_http(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch) as c:
        for kind in ("skills", "plugins"):
            r = c.get("/api/customize/discover", params={"kind": kind})
            assert r.status_code == 200, r.text
            d = r.json()
            assert len(d["for_you"]) == 6 and len(d["new"]) == 6
            assert d["popular_label"] == "featured"                      # sin contadores reales: «Destacadas»
            assert len(d["popular"]) == 6
            assert all("installs" not in x for x in d["popular"])       # nunca cifras de instalaciones inventadas
            assert d["categories"] and all({"slug", "label", "count"} <= set(x) for x in d["categories"])
            assert all(not k.startswith("_") for x in d["for_you"] for k in x)
            # estable en el mismo día
            assert c.get("/api/customize/discover", params={"kind": kind}).json()["for_you"] == d["for_you"]
        assert c.get("/api/customize/discover", params={"kind": "otro"}).status_code == 422


def test_para_ti_sigue_el_contexto_y_no_en_incognito(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch) as c:
        ctx = "necesito optimizar una consulta sql lenta en postgres con índices"
        d = c.get("/api/customize/discover", params={"kind": "skills", "context": ctx}).json()
        assert d["for_you"][0]["id"] == "sql-optimization"
        inc = c.get("/api/customize/discover", params={"kind": "skills", "context": ctx, "incognito": True}).json()
        base = c.get("/api/customize/discover", params={"kind": "skills"}).json()
        assert inc["for_you"] == base["for_you"]                          # incógnito = como sin historial


def test_list_por_seccion_categoria_busqueda_y_pagina(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch) as c:
        d = c.get("/api/customize/discover", params={"kind": "plugins"}).json()
        cat = d["categories"][0]
        r = c.get("/api/customize/list", params={"kind": "plugins", "category": cat["slug"]}).json()
        assert r["total"] == cat["count"] and all(x["category"] == cat["slug"] for x in r["items"])
        todos = c.get("/api/customize/list", params={"kind": "plugins"}).json()
        assert todos["pages"] >= 2 and len(todos["items"]) == 30
        assert c.get("/api/customize/list", params={"kind": "plugins", "page": 2}).json()["page"] == 2
        nuevas = c.get("/api/customize/list", params={"kind": "plugins", "section": "new"}).json()
        assert [x["id"] for x in nuevas["items"][:6]] == [x["id"] for x in d["new"]]
        q = c.get("/api/customize/list", params={"kind": "skills", "q": "sql"}).json()
        assert any(x["id"] == "sql-optimization" for x in q["items"])
        assert c.get("/api/customize/list", params={"kind": "skills", "section": "x"}).status_code == 422
        assert c.get("/api/customize/list", params={"kind": "skills", "sort": "x"}).status_code == 422


def test_semilla_diaria_cambia_de_dia():
    from app.routes.customize import secciones
    items = [{"id": f"s{i}", "name": f"S{i}", "_text": "", "added_at": i, "category": "x"} for i in range(30)]
    a = secciones(items, "skills", hoy=dt.date(2026, 11, 20))["for-you"][:6]
    b = secciones(items, "skills", hoy=dt.date(2026, 11, 20))["for-you"][:6]
    c = secciones(items, "skills", hoy=dt.date(2026, 11, 21))["for-you"][:6]
    assert a == b and a != c


def test_hub_de_descubrir_usa_la_api_y_respeta_incognito():
    """UX-004: DiscoverHub.jsx pide /api/customize/discover y /list, no manda contexto en incógnito y tiene rutas profundas."""
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "frontend/src/components/DiscoverHub.jsx").read_text(encoding="utf-8")
    assert "'/api/customize/discover'" in src and "'/api/customize/list'" in src
    assert "incognito() ? '' : ctx()" in src
    assert "formatRoute(" in src and "history.replaceState" in src
    assert "StateLoading" in src and "StateEmpty" in src and "StateError" in src          # carga, vacío y error
    panel = (Path(__file__).resolve().parents[1] / "frontend/src/components/CustomizePanel.jsx").read_text(encoding="utf-8")
    assert panel.count("<DiscoverHub ") == 2                                               # skills y plugins
