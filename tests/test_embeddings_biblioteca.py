"""Apartado Embeddings de la biblioteca."""
from app.memory import embeddings as emb
from app.memory.embedding_catalog import CATALOG, save_choice, saved_choice, valid_ids


def test_catalogo_coherente():
    ids = [c["id"] for c in CATALOG]
    assert len(ids) == len(set(ids)) and "bge-m3" in ids and "nomic-embed-text" in ids
    assert sum(1 for c in CATALOG if c["recommended"]) == 1
    for c in CATALOG:
        assert c["dim"] > 0 and c["gb"] > 0 and 1 <= c["quality"] <= 5 and 1 <= c["speed"] <= 5


def test_nuevos_modelos_tienen_ficha_y_el_respaldo_sigue_siendo_nomic():
    assert emb.spec_for("snowflake-arctic-embed2:568m").prefix_id == "arctic-v1"
    assert emb.spec_for("nomic-embed-text-v2-moe").prefix_id == "nomic-prefix-v1"
    assert emb.FALLBACK.name == "nomic-embed-text"
    assert emb.choose_model(["nomic-embed-text:latest", "bge-m3:latest"]) == "bge-m3:latest"


def test_eleccion_guardada(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    assert saved_choice() is None
    save_choice("bge-m3")
    assert saved_choice() == "bge-m3"
    save_choice(None)
    assert saved_choice() is None
    assert "bge-m3" in valid_ids() and "qwen3-embedding" in valid_ids()


def test_endpoint_lista_y_rechaza_no_instalado(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    from app import create_app
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))

    async def fake(self):
        return ["nomic-embed-text:latest"]
    monkeypatch.setattr(emb.EmbedClient, "list_installed", fake)
    with TestClient(create_app()) as c:
        r = c.get("/api/models/embeddings").json()
        by = {m["id"]: m for m in r["models"]}
        assert by["nomic-embed-text"]["installed"] and not by["bge-m3"]["installed"]
        assert by["bge-m3"]["pull"] == "ollama pull bge-m3"
        x = c.put("/api/models/embeddings/active", json={"model": "bge-m3"})
        assert x.status_code == 409 and x.json()["pull"] == "ollama pull bge-m3"
        assert c.put("/api/models/embeddings/active", json={"model": "inventado"}).status_code == 400


# ── Errores que provocaban un mal uso de los embeddings ─────────────────────────────────────────
def test_etiqueta_pedida_no_se_sustituye_por_otra_del_mismo_modelo():
    inst = ["qwen3-embedding:0.6b", "bge-m3:latest"]
    assert emb.choose_model(inst, forced="qwen3-embedding:4b") is None          # antes devolvía el 0.6b
    assert emb.choose_model(inst, forced="qwen3-embedding:0.6b") == "qwen3-embedding:0.6b"
    assert emb.choose_model(inst, forced="bge-m3") == "bge-m3:latest"


def test_esquema_distingue_etiquetas_con_distinta_dimension():
    assert emb.scheme_for("qwen3-embedding:0.6b", 1024) != emb.scheme_for("qwen3-embedding:4b", 1024)
    assert emb.scheme_for("nomic-embed-text:latest", 768) == emb.scheme_for("nomic-embed-text", 768)


def test_cambiar_de_etiqueta_deja_los_hechos_pendientes_de_reindexar(tmp_path):
    import asyncio

    from app.memory.store import SemanticMemoryStore
    s = SemanticMemoryStore(db_path=str(tmp_path / "m.db"), embed_model="qwen3-embedding:0.6b")
    v = emb.normalize([1.0, 0.0, 0.0])

    async def fake(self, texts, kind="document"):
        return [v for _ in texts]
    s.embed.embed_batch = fake.__get__(s.embed)
    asyncio.run(s.add_fact("Vive en Badalona"))
    assert s.stale_count() == 0
    s.embed.model = "qwen3-embedding:4b"
    assert s.stale_count() == 1
    st = s.embeddings_status()
    assert st["pending"] == 1 and st["facts"] == 1 and st["running"] is False


def test_put_no_guarda_si_el_modelo_no_devuelve_vectores(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    from app import create_app
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))

    async def inst(self):
        return ["bge-m3:latest"]

    async def nada(self, texts, kind="document"):
        self.last_error = "HTTP 500 simulado"
        return [None for _ in texts]
    monkeypatch.setattr(emb.EmbedClient, "list_installed", inst)
    monkeypatch.setattr(emb.EmbedClient, "embed_batch", nada)
    with TestClient(create_app()) as c:
        r = c.put("/api/models/embeddings/active", json={"model": "bge-m3"})
        assert r.status_code == 502 and "no devuelve vectores" in r.json()["error"]
        assert saved_choice() is None                                            # no se guardó nada
        assert c.get("/api/models/embeddings/status").status_code == 200
