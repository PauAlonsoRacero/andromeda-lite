"""AND-16 — embeddings intercambiables: el índice nuevo se construye aparte y se conmuta atómicamente."""
import asyncio

import pytest

from app.memory import embeddings as emb
from app.memory import store as S
from test_memory_store_v12 import hash_vec


def run(c):
    return asyncio.run(c)


class Modelo:
    """Embeddings falsos con nombre de modelo, dimensión y fallo programables."""
    def __init__(self, store, dim=64, falla_tras=None):
        self.dim, self.falla_tras, self.llamadas = dim, falla_tras, 0
        store.embed.embed_batch = self._batch

    async def _batch(self, texts, kind="document"):
        self.llamadas += 1
        if self.falla_tras is not None and self.llamadas > self.falla_tras:
            return [None for _ in texts]
        return [emb.normalize(hash_vec(t, self.dim)) for t in texts]


@pytest.fixture
def store(tmp_path):
    s = S.SemanticMemoryStore(db_path=str(tmp_path / "m.db"), ollama_url="http://127.0.0.1:1", embed_model="nomic-embed-text")
    yield s
    s.close()


def _esquemas(s):
    with s._lock:
        return {r[0]: r[1] for r in s._db().execute("SELECT id, vec_scheme FROM memories")}


def _con_indice_viejo(store, n=6):
    Modelo(store, dim=32)
    for i in range(n):
        run(store.add_fact(f"dato {i} sobre badalona y mucho más", decide=False))
    viejo = {s for s in _esquemas(store).values()}
    assert len(viejo) == 1 and None not in viejo
    return viejo.pop()


def test_cambio_de_modelo_construye_aparte_y_conserva_el_anterior_si_falla(store):
    viejo = _con_indice_viejo(store)
    store.embed.model = "bge-m3"
    m = Modelo(store, dim=48, falla_tras=1)                     # el 2.º lote falla (batch=2 → 3 lotes)
    run(store.backfill_embeddings(batch=2))
    assert m.llamadas >= 2
    assert set(_esquemas(store).values()) == {viejo}            # NADA se ha tocado en el índice activo
    assert store.shadow_count() == 2 and store.stale_count() == 4
    assert store.embeddings_status()["shadow"] == 2


def test_busqueda_sigue_disponible_por_palabras_mientras_se_reindexa(store):
    _con_indice_viejo(store)
    store.embed.model = "bge-m3"
    Modelo(store, dim=48, falla_tras=1)
    run(store.backfill_embeddings(batch=2))
    res = run(store.search("badalona", k=5, min_similarity=0.0))
    assert len(res) >= 1                                        # BM25 mientras el índice nuevo no está completo


def test_swap_atomico_cuando_el_nuevo_cubre_todo_y_reanuda_lo_hecho(store):
    _con_indice_viejo(store)
    store.embed.model = "bge-m3"
    Modelo(store, dim=48, falla_tras=1)
    run(store.backfill_embeddings(batch=2))                     # parcial
    assert store.shadow_count() == 2
    m2 = Modelo(store, dim=48)
    n = run(store.backfill_embeddings(batch=2))
    assert n == 4 and m2.llamadas == 2                          # solo recalcula lo que faltaba
    nuevo = emb.scheme_for("bge-m3", 48)
    assert set(_esquemas(store).values()) == {nuevo}
    assert store.shadow_count() == 0 and store.stale_count() == 0
    assert store.embeddings_status()["pending"] == 0


def test_fallo_del_swap_hace_rollback_y_conserva_el_indice_anterior(store, monkeypatch):
    viejo = _con_indice_viejo(store)
    store.embed.model = "bge-m3"
    Modelo(store, dim=48)
    import sqlite3
    real = store.swap_index
    def roto():
        c = store._db()
        orig = c.execute
        class Proxy:
            def __getattr__(self, n): return getattr(c, n)
            def execute(self, sql, *a):
                if sql.startswith("DELETE FROM memory_vec_shadow") and "WHERE" not in sql:
                    raise sqlite3.OperationalError("disco lleno simulado")
                return orig(sql, *a)
        store._conn = Proxy()
        try:
            return real()
        finally:
            store._conn = c
    monkeypatch.setattr(store, "swap_index", roto)
    run(store.backfill_embeddings(batch=3))
    assert set(_esquemas(store).values()) == {viejo}            # rollback: el índice anterior intacto
    assert store.shadow_count() == 6
    assert "swap" in (store._reindex.get("error") or "")
    monkeypatch.undo()
    assert store.swap_index() == 6                              # reintento: ahora sí
    assert set(_esquemas(store).values()) == {emb.scheme_for("bge-m3", 48)}


def test_vectores_de_otro_modelo_nunca_se_mezclan_en_el_ranking(store):
    _con_indice_viejo(store)
    store.embed.model = "bge-m3"
    Modelo(store, dim=48, falla_tras=1)
    run(store.backfill_embeddings(batch=2))
    ca = store._load()
    nuevo = store.current_scheme(48)
    assert all(r.scheme != nuevo for r in ca["rows"])           # los paralelos no están en el índice activo
    qv = emb.normalize(hash_vec("badalona", 48))
    res = store._rank("badalona", qv, 5, None, 0.0, None, False)
    assert all(r["similarity"] is not None for r in res)        # no revienta por dimensiones distintas


def test_cambiar_otra_vez_de_modelo_descarta_la_construccion_abandonada(store):
    _con_indice_viejo(store)
    store.embed.model = "bge-m3"
    Modelo(store, dim=48, falla_tras=1)
    run(store.backfill_embeddings(batch=2))
    assert store.shadow_count() == 2
    store.embed.model = "qwen3-embedding:0.6b"
    Modelo(store, dim=40)
    run(store.backfill_embeddings(batch=3))
    assert set(_esquemas(store).values()) == {emb.scheme_for("qwen3-embedding:0.6b", 40)}


def test_borrar_o_reescribir_un_hecho_quita_su_vector_paralelo(store):
    _con_indice_viejo(store, 4)
    store.embed.model = "bge-m3"
    Modelo(store, dim=48, falla_tras=1)
    run(store.backfill_embeddings(batch=2))
    with store._lock:
        ids = [r[0] for r in store._db().execute("SELECT mem_id FROM memory_vec_shadow")]
    assert len(ids) == 2
    run(store.delete(ids[0]))
    assert store.shadow_count() == 1


def test_base_antigua_sin_tabla_paralela_se_lee_igual(tmp_path):
    import sqlite3
    s = S.SemanticMemoryStore(db_path=str(tmp_path / "v.db"), ollama_url="http://127.0.0.1:1")
    run(s.add_fact("algo viejo", decide=False))
    s.close()
    c = sqlite3.connect(tmp_path / "v.db")
    c.execute("DROP TABLE memory_vec_shadow")
    c.commit(); c.close()
    s2 = S.SemanticMemoryStore(db_path=str(tmp_path / "v.db"), ollama_url="http://127.0.0.1:1")
    try:
        assert s2.stale_count() >= 0 and s2.shadow_count() == 0
        assert len(run(s2.list_all())) == 1
    finally:
        s2.close()


def test_prioridad_de_modelos_no_cambia():
    assert emb.choose_model(["nomic-embed-text:latest", "bge-m3:latest"]) == "bge-m3:latest"
