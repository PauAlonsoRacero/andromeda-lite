"""NEW-19 — personalización inferida: hipótesis editables con categorías opt-in, caducidad y sin recrear lo descartado.
El contrato declarado/inferido/confirmado es el de NEW-24 (una sola implementación)."""
import asyncio

import pytest

from app.memory import blocks as mb
from app.memory import store as S


def run(c):
    return asyncio.run(c)


@pytest.fixture
def store(tmp_path):
    s = S.SemanticMemoryStore(db_path=str(tmp_path / "memory.db"), ollama_url="http://127.0.0.1:1")
    yield s
    s.close()


def test_inferencia_incorrecta_corregible(store):
    mid = run(store.add_fact("Prefiere Java", origin="ai", category="preference"))
    r = mb.update_block(store, mid, value="Prefiere Kotlin", by="user")
    assert r["ok"]
    b = next(x for x in mb.list_blocks(store) if x.id == mid)
    assert b.value == "Prefiere Kotlin" and b.belief == "declared"              # corregido por el usuario = declarado


def test_categoria_sensible_es_opt_in(store):
    assert "sensitive" in store.disabled_categories()
    assert run(store.add_fact("Tiene diabetes tipo 2", origin="ai", category="general")) == ""
    store.set_category_enabled("sensitive", True)
    assert "sensitive" not in store.disabled_categories()
    assert run(store.add_fact("Tiene diabetes tipo 2", origin="ai", category="general"))
    store.set_category_enabled("sensitive", False)
    assert "sensitive" in store.disabled_categories()


def test_desactivar_categoria_retira_lo_inferido_y_no_lo_recrea(store):
    inf = run(store.add_fact("Le gusta el café solo", origin="ai", category="preference"))
    dec = run(store.add_fact("Mi color favorito es el verde", category="preference"))
    r = store.set_category_enabled("preference", False)
    assert r["retired"] == 1
    vivos = {b.id for b in mb.list_blocks(store)}
    assert inf not in vivos and dec in vivos                                   # lo declarado es del usuario: no se toca
    assert run(store.add_fact("Le gusta el té rojo", origin="ai", category="preference")) == ""
    assert run(store.add_fact("Le gusta el té rojo", origin="ai", category="preference", by="consolidador")) == ""
    store.set_category_enabled("preference", True)
    assert run(store.add_fact("Le gusta el té rojo", origin="ai", category="preference"))


def test_descartado_no_se_recrea_desde_derivados(store):
    mid = run(store.add_fact("Trabaja de noche", origin="ai"))
    store.reject(mid)
    assert run(store.add_fact("Trabaja de noche", origin="consolidador", evidence_kind="derived")) == ""
    assert run(store.add_fact("Trabaja de noche", origin="imported")) == ""


def test_preferencia_temporal(store):
    run(store.add_fact("Hoy quiere respuestas muy breves", origin="ai", expires_at="2001-01-01T00:00:00Z"))
    run(store.add_fact("Quiere ejemplos de código", origin="ai"))
    textos = [h["content"] for h in run(store.search("respuestas breves ejemplos código", k=5))]
    assert "Quiere ejemplos de código" in textos and all("breves" not in t for t in textos)


def test_deshacer_un_rechazo(store):
    mid = run(store.add_fact("Usa Fedora", origin="ai"))
    store.reject(mid)
    log = next(e for e in store.history(limit=10) if e["op"] == "reject")
    assert store.undo(log["id"])
    assert any(b.id == mid for b in mb.list_blocks(store))
    assert not store.is_rejected_text("Usa Fedora")


def _client(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    from fastapi.testclient import TestClient
    from app import create_app
    return TestClient(create_app())


def test_http_categorias(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch) as c:
        cats = {x["category"]: x["enabled"] for x in c.get("/api/memory/personalization").json()["categories"]}
        assert cats["sensitive"] is False and cats["preference"] is True
        r = c.put("/api/memory/personalization/preference", json={"enabled": False})
        assert r.status_code == 200 and r.json()["enabled"] is False
        assert c.put("/api/memory/personalization/preference", json={"enabled": "no"}).status_code == 422
        cats = {x["category"]: x["enabled"] for x in c.get("/api/memory/personalization").json()["categories"]}
        assert cats["preference"] is False
