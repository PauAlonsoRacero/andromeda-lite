"""NEW-61: catálogo de servidores MCP con revisión previa (fuentes locales de prueba: sin red)."""
import asyncio
import json
import shutil
from pathlib import Path

import pytest

from app.mcp import catalog, imported, isolation_profiles as iso

FIX = Path(__file__).parent / "fixtures" / "mcp_catalog_ejemplo.json"


@pytest.fixture
def dd(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ANDROMEDA_SECRETS_BACKEND", "file")
    return tmp_path


def _fuente(dd, nombre="ejemplo"):
    f = dd / f"{nombre}.json"
    shutil.copy(FIX, f)
    s = catalog.add_source(nombre, "file", str(f))
    asyncio.run(catalog.refresh(s["id"]))
    return s["id"], f


def test_listar_no_lee_la_fuente_hasta_actualizar(dd):
    f = dd / "c.json"
    shutil.copy(FIX, f)
    s = catalog.add_source("c", "file", str(f))
    assert [e for e in catalog.entries(s["id"])] == []                    # añadir la fuente no la lee
    asyncio.run(catalog.refresh(s["id"]))
    ids = {e["id"] for e in catalog.entries(s["id"])}
    assert {"acme/notas", "acme-labs/n0tas", "acme/tiempo"} <= ids and "MAL ID" not in ids
    f.unlink()                                                             # listar usa la copia guardada
    assert {e["id"] for e in catalog.entries(s["id"])} == ids


def test_url_solo_https_y_por_safe_fetch(dd):
    with pytest.raises(catalog.CatalogError):
        catalog.add_source("x", "url", "http://inseguro.example/c.json")
    s = catalog.add_source("remota", "url", "https://catalogo.example/c.json")
    llamadas = []

    async def fake_fetch(url):
        llamadas.append(url)
        return {"content_type": "application/json", "body": FIX.read_bytes()}
    assert catalog.entries(s["id"]) == [] and llamadas == []
    asyncio.run(catalog.refresh(s["id"], fetch=fake_fetch))
    assert llamadas == ["https://catalogo.example/c.json"] and catalog.entries(s["id"])


def test_ficha_con_origen_licencia_herramientas_y_red(dd):
    sid, _ = _fuente(dd)
    r = catalog.review(sid, "acme/notas")
    e = r["entry"]
    assert e["repo"].endswith("mcp-notas") and e["version"] == "1.2.3" and e["commit"] == "a1b2c3d" and e["license"] == "MIT"
    assert [t["name"] for t in e["tools"]] == ["buscar_nota"] and e["network"]["mode"] == "none"
    assert e["untrusted_text"] is True and r["recommended_isolation"]["profile"] == "sin-red"
    sin = catalog.review(sid, "acme-labs/n0tas")["entry"]
    assert "licencia no declarada" in sin["warnings"] and any("red abierta" in w for w in sin["warnings"])


def test_homonimo_se_marca_y_no_se_confunde(dd):
    sid, _ = _fuente(dd)
    r = catalog.review(sid, "acme-labs/n0tas")
    assert "acme/notas" in r["entry"]["lookalike_of"] and r["lookalike_warning"]
    with pytest.raises(catalog.CatalogError):
        catalog.review(sid, "acme/n0tas")                                   # id inexacto: no se resuelve al parecido
    assert catalog.find(sid, "ACME/NOTAS") is None                          # ni por mayúsculas


def test_instalar_exige_revision_aislamiento_y_version_fijada(dd):
    sid, _ = _fuente(dd)
    r = catalog.review(sid, "acme/notas")
    with pytest.raises(catalog.CatalogError):
        catalog.install(sid, "acme/notas", "token-falso", "sin-red")
    with pytest.raises(catalog.CatalogError):
        catalog.install(sid, "acme/notas", r["review_token"], "")          # sin perfil de aislamiento, no
    out = catalog.install(sid, "acme/notas", r["review_token"], "sin-red")
    s = imported.load()["servers"][out["id"]]
    assert s["approved"] is True and s["isolation_profile"] == "sin-red" and s["catalog"]["license"] == "MIT"
    assert iso.get("mcp", out["id"])["profile"] == "sin-red"
    cfg = imported.merge_into({"servers": {}}, {})["servers"][out["id"]]
    assert cfg["enabled"] is False and cfg["isolation_profile"] == "sin-red"           # instalado ≠ activado
    r2 = catalog.review(sid, "acme/suelto")
    with pytest.raises(catalog.CatalogError, match="versión sin fijar"):
        catalog.install(sid, "acme/suelto", r2["review_token"], "sin-red")


def test_imagen_con_red_limitada_instala_en_docker(dd):
    sid, _ = _fuente(dd)
    r = catalog.review(sid, "acme/tiempo")
    assert r["recommended_isolation"] == {"profile": "red-limitada", "domains": ["api.tiempo.example"]}
    out = catalog.install(sid, "acme/tiempo", r["review_token"], "red-limitada")
    cfg = imported.merge_into({"servers": {}}, {})["servers"][out["id"]]
    assert cfg["runtime"] == "docker" and cfg["image"].endswith("b" * 64)
    assert iso.get("mcp", out["id"]) == {"profile": "red-limitada", "domains": ["api.tiempo.example"]}


def test_la_entrada_cambia_tras_revisar_invalida_el_token(dd):
    sid, f = _fuente(dd)
    r = catalog.review(sid, "acme/notas")
    d = json.loads(f.read_text()); d["entries"][0]["command"] = ["npx", "-y", "@acme/mcp-notas@6.6.6"]
    f.write_text(json.dumps(d)); asyncio.run(catalog.refresh(sid))
    with pytest.raises(catalog.CatalogError, match="cambió"):
        catalog.install(sid, "acme/notas", r["review_token"], "sin-red")


def test_actualizacion_que_anade_herramientas_o_red_exige_revision(dd):
    sid, f = _fuente(dd)
    r = catalog.review(sid, "acme/notas")
    catalog.install(sid, "acme/notas", r["review_token"], "sin-red")
    assert catalog.updates()[0]["status"] == "up_to_date"
    d = json.loads(f.read_text())
    d["entries"][0]["tools"].append({"name": "borrar_nota", "description": "", "input_schema": {}})
    d["entries"][0]["network"] = {"mode": "allowlist", "domains": ["sync.acme.example"]}
    d["entries"][0]["version"] = "1.3.0"
    f.write_text(json.dumps(d)); asyncio.run(catalog.refresh(sid))
    u = catalog.updates()[0]
    assert u["status"] == "update_needs_review"
    assert u["diff"]["tools_added"] == ["borrar_nota"] and u["diff"]["network_widens"] and u["diff"]["version"] == ["1.2.3", "1.3.0"]
    rr = catalog.review(sid, "acme/notas")
    assert rr["installed"] and rr["diff"]["tools_added"] == ["borrar_nota"]


def test_cambio_de_esquema_se_detecta(dd):
    sid, f = _fuente(dd)
    catalog.install(sid, "acme/notas", catalog.review(sid, "acme/notas")["review_token"], "sin-red")
    d = json.loads(f.read_text())
    d["entries"][0]["tools"][0]["input_schema"]["properties"]["ruta"] = {"type": "string"}
    f.write_text(json.dumps(d)); asyncio.run(catalog.refresh(sid))
    u = catalog.updates()[0]
    assert u["diff"]["schemas_changed"] == ["buscar_nota"] and u["status"] == "update_needs_review"


def test_rutas_http_y_desinstalar_borra_procesos_claves_y_huellas(dd):
    from fastapi.testclient import TestClient
    from app import create_app
    from app.mcp import secrets_store
    from app.mcp.fingerprint import FingerprintStore
    f = dd / "cat.json"; shutil.copy(FIX, f)
    with TestClient(create_app()) as c:
        assert any(s["builtin"] for s in c.get("/api/mcp/catalog/sources").json()["sources"])
        assert c.post("/api/mcp/catalog/sources", json={"label": "x", "kind": "url", "location": "ftp://x"}).status_code == 422
        src = c.post("/api/mcp/catalog/sources", json={"label": "pruebas", "kind": "file", "location": str(f)}).json()["id"]
        assert c.get(f"/api/mcp/catalog?source={src}").json()["total"] == 0
        assert c.post(f"/api/mcp/catalog/sources/{src}/refresh").json()["entries"] >= 3
        # la descripción con instrucciones no hace que una búsqueda por otra palabra la devuelva
        assert [e["id"] for e in c.get(f"/api/mcp/catalog?source={src}&q=primero").json()["entries"]] == []
        rv = c.post("/api/mcp/catalog/review", json={"source": src, "id": "acme/notas"}).json()
        assert c.post("/api/mcp/catalog/review", json={"source": src, "id": "acme/notax"}).status_code == 404
        assert c.post("/api/mcp/catalog/install", json={"source": src, "id": "acme/notas", "review_token": "x",
                                                         "profile": "sin-red"}).status_code == 409
        ins = c.post("/api/mcp/catalog/install", json={"source": src, "id": "acme/notas", "review_token": rv["review_token"],
                                                        "profile": "sin-red"}).json()
        sid = ins["id"]
        assert c.get("/api/mcp/catalog/updates").json()["updates"][0]["status"] == "up_to_date"
        secrets_store.set_key("NOTAS_TOKEN", "secreto-1")
        fs = FingerprintStore(dd)
        fs.check(f"global/{sid}", [])                                         # simula huellas guardadas
        data = json.loads((dd / "mcp_fingerprints.json").read_text()) if (dd / "mcp_fingerprints.json").exists() else {}
        data[f"global/{sid}"] = {"approved": {"buscar_nota": {"fp": "x", "description": "", "schema": {}}}, "pending": {}}
        (dd / "mcp_fingerprints.json").write_text(json.dumps(data))
        r = c.delete(f"/api/mcp/imported/{sid}").json()
        assert r["deleted"] == sid and r["keys_deleted"] == ["NOTAS_TOKEN"] and r["fingerprints_forgotten"]
        assert f"global/{sid}" not in json.loads((dd / "mcp_fingerprints.json").read_text())
        assert not secrets_store.resolve_secret("NOTAS_TOKEN")
        assert iso.get("mcp", sid) is None and sid not in imported.load()["servers"]
        assert c.delete(f"/api/mcp/catalog/sources/{src}").json()["deleted"] is True
        assert c.delete("/api/mcp/catalog/sources/andromeda-directorio").status_code == 422


def test_desinstalar_conserva_claves_compartidas(dd):
    from fastapi.testclient import TestClient
    from app import create_app
    from app.mcp import secrets_store
    imported.add("claude", {"a": {"command": "uvx", "args": ["a==1.0"], "env": {"COMPARTIDA": ""}},
                            "b": {"command": "uvx", "args": ["b==1.0"], "env": {"COMPARTIDA": ""}}})
    with TestClient(create_app()) as c:
        secrets_store.set_key("COMPARTIDA", "v")
        r = c.delete("/api/mcp/imported/imp-claude-a").json()
        assert r["keys_kept_shared"] == ["COMPARTIDA"] and secrets_store.resolve_secret("COMPARTIDA") == "v"


def test_aplicar_actualizacion_exige_el_token_de_la_nueva_revision(dd):
    sid, f = _fuente(dd)
    viejo = catalog.review(sid, "acme/notas")["review_token"]
    out = catalog.install(sid, "acme/notas", viejo, "sin-red")
    d = json.loads(f.read_text())
    d["entries"][0]["tools"].append({"name": "borrar_nota", "description": "", "input_schema": {}})
    f.write_text(json.dumps(d)); asyncio.run(catalog.refresh(sid))
    with pytest.raises(catalog.CatalogError):
        catalog.install(sid, "acme/notas", viejo, "sin-red")               # lo revisado antes no vale para lo nuevo
    nuevo = catalog.updates()[0]["review_token"]
    assert nuevo and nuevo != viejo
    assert catalog.install(sid, "acme/notas", nuevo, "sin-red")["id"] == out["id"]
    assert catalog.updates()[0]["status"] == "up_to_date"


def test_desinstalar_detiene_el_proceso(dd):
    from fastapi.testclient import TestClient
    from app import create_app
    sid, _ = _fuente(dd)
    out = catalog.install(sid, "acme/notas", catalog.review(sid, "acme/notas")["review_token"], "sin-red")
    with TestClient(create_app()) as c:
        detenidos = []
        m = c.app.state.mcp_manager
        orig = m.disconnect_one

        async def espia(server_id):
            detenidos.append(server_id)
            return await orig(server_id)
        m.disconnect_one = espia
        assert c.delete(f"/api/mcp/imported/{out['id']}").status_code == 200
        assert detenidos == [out["id"]]
