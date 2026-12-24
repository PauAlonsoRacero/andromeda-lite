"""ECO-04: marketplaces propios. Índice validado por esquema, hash, sin ejecutar nada, `official` solo con verificación."""
import asyncio
import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app import marketplaces as mk  # noqa: E402

INDEX = {"name": "Mi tienda", "owner": {"name": "Yo"}, "plugins": [
    {"name": "uno", "description": "Plugin uno", "source": {"source": "url", "url": "https://example.org/uno.git"}, "category": "code"},
    {"name": "dos", "description": "Plugin dos", "source": "./plugins/dos"},
    {"name": "malo", "source": {"source": "url", "url": "http://example.org/malo.git"}},      # http: se descarta
    {"name": "../raro", "source": {"source": "url", "url": "https://example.org/x.git"}},    # id no válido
]}


def _fetcher(obj, calls=None):
    async def f(url):
        if calls is not None:
            calls.append(url)
        return {"url": url, "status": 200, "content_type": "application/json", "body": json.dumps(obj).encode()}
    return f


def test_validar_indice_acepta_buenos_y_descarta_malos():
    ents, errs = mk.validate_index(INDEX, "https://example.org/m/marketplace.json")
    ids = [e["id"] for e in ents]
    assert ids == ["uno", "dos"]
    assert ents[0]["source"]["url"] == "https://example.org/uno.git"
    assert ents[1]["source"]["url"] == "https://example.org/m" and ents[1]["source"]["path"] == "plugins/dos"
    assert len(errs) == 2 and all("malo" in e or "raro" in e for e in errs)


@pytest.mark.parametrize("raw", [[], "x", {"plugins": "no"}, {"name": "a"}])
def test_indice_invalido_se_rechaza(raw):
    with pytest.raises(mk.MarketplaceError):
        mk.validate_index(raw, "https://example.org/m.json")


def test_alta_guarda_hash_y_nunca_es_oficial(tmp_path):
    st = mk.MarketplaceStore(tmp_path)
    m = asyncio.run(st.add("https://example.org/m/marketplace.json", _fetcher(INDEX)))
    assert m["verified"] is False and m["official"] is False and len(m["sha256"]) == 64 and m["count"] == 2
    assert st.get(m["id"])["name"] == "Mi tienda"
    assert [e["marketplace"]["id"] for e in st.entries()] == [m["id"]] * 2
    assert all(e["official"] is False for e in st.entries())


def test_solo_https_y_sin_credenciales(tmp_path):
    st = mk.MarketplaceStore(tmp_path)
    for u in ("http://example.org/m.json", "file:///etc/passwd", "https://user:pw@example.org/m.json", "ftp://x/m.json"):
        with pytest.raises(mk.MarketplaceError):
            asyncio.run(st.add(u, _fetcher(INDEX)))


def test_verificado_solo_si_la_url_esta_en_la_lista_conocida(tmp_path):
    st = mk.MarketplaceStore(tmp_path)
    url = sorted(mk.VERIFIED_URLS)[0]
    m = asyncio.run(st.add(url, _fetcher(INDEX)))
    assert m["verified"] is True
    st.mark_unverified = None
    otro = asyncio.run(st.add("https://example.org/otra/marketplace.json", _fetcher(INDEX)))
    assert otro["verified"] is False


def test_refresco_detecta_cambio_y_error_conserva_lo_anterior(tmp_path):
    st = mk.MarketplaceStore(tmp_path)
    m = asyncio.run(st.add("https://example.org/m/marketplace.json", _fetcher(INDEX)))
    cambiado = {**INDEX, "plugins": INDEX["plugins"][:1]}
    r = asyncio.run(st.refresh(m["id"], _fetcher(cambiado)))
    assert r["changed"] is True and r["count"] == 1 and r["sha256"] != m["sha256"]

    async def roto(url):
        raise RuntimeError("sin red")
    r2 = asyncio.run(st.refresh(m["id"], roto))
    assert r2["error"] and r2["count"] == 1                 # lo anterior se conserva


def test_quitar_marketplace(tmp_path):
    st = mk.MarketplaceStore(tmp_path)
    m = asyncio.run(st.add("https://example.org/m/marketplace.json", _fetcher(INDEX)))
    assert st.remove(m["id"]) is True and st.remove(m["id"]) is False and st.entries() == []


def test_persistencia_y_sin_texto_ejecutable(tmp_path):
    st = mk.MarketplaceStore(tmp_path)
    asyncio.run(st.add("https://example.org/m/marketplace.json", _fetcher(INDEX)))
    again = mk.MarketplaceStore(tmp_path)
    assert len(again.list()) == 1
    assert "http://example.org/malo.git" not in (tmp_path / "marketplaces.json").read_text(encoding="utf-8")


# ------------------------------------------------------------------ rutas
@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "d"))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "w"))
    (tmp_path / "w").mkdir()
    from app import create_app
    app = create_app()
    app.state.marketplace_fetcher = _fetcher(INDEX)
    with TestClient(app, base_url="http://127.0.0.1:8771") as c:
        c.headers.update({"X-Andromeda-Token": app.state.session_token, "Origin": "http://127.0.0.1:8771"})
        yield c


def test_rutas_alta_directorio_y_baja(client):
    r = client.post("/api/plugins/marketplaces", json={"url": "https://example.org/m/marketplace.json"})
    assert r.status_code == 200, r.text
    mid = r.json()["id"]
    assert client.get("/api/plugins/marketplaces").json()["marketplaces"][0]["id"] == mid
    d = client.get("/api/plugins/directory").json()
    ajenos = [p for p in d["plugins"] if p.get("origin") == "marketplace"]
    assert {p["id"] for p in ajenos} == {"uno", "dos"} and all(p["official"] is False for p in ajenos)
    assert all(p["marketplace"]["verified"] is False for p in ajenos)
    assert client.post(f"/api/plugins/marketplaces/{mid}/refresh").json()["count"] == 2
    assert client.delete(f"/api/plugins/marketplaces/{mid}").json()["success"] is True
    assert not [p for p in client.get("/api/plugins/directory").json()["plugins"] if p.get("origin") == "marketplace"]


def test_ruta_rechaza_url_mala(client):
    assert client.post("/api/plugins/marketplaces", json={"url": "http://example.org/m.json"}).status_code == 400
    assert client.post("/api/plugins/marketplaces", json={}).status_code == 400


def test_instalar_desde_marketplace_exige_que_este_registrado(client):
    r = client.post("/api/plugins/install", json={"id": "uno", "marketplace": "no-existe"})
    assert r.status_code == 404
