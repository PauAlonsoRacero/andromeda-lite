"""AND-15 · «olvidar» elimina también el vector (fila e índice paralelo) y el TTL (`expires_at`) se barre/purga de verdad."""
import asyncio
import time
from array import array

import pytest

from app.memory import embeddings as emb
from app.memory import store as S
from app.memory.vector_index import BruteForceIndex, make_index, purge_expired


@pytest.fixture
def store(tmp_path):
    s = S.SemanticMemoryStore(db_path=str(tmp_path / "m.db"), ollama_url="http://127.0.0.1:1")

    async def sin_vec(texts, kind="document"):
        return [None for _ in texts]
    s.embed.embed_batch = sin_vec
    yield s
    s.close()


def _add(s, t, **kw):
    return asyncio.run(s.add_fact(t, decide=False, **kw))


def _con_vector(s, mid, valores=(1.0, 0.0, 0.0)):
    """Deja un vector en la fila Y en el índice paralelo (el de un reindexado en curso)."""
    blob = emb.pack(array("f", valores))
    c = s._db()
    c.execute("UPDATE memories SET vec=?, vec_scheme=? WHERE id=?", (blob, s._scheme(3), mid))
    c.execute("INSERT OR REPLACE INTO memory_vec_shadow (mem_id, vec, scheme, built_at) VALUES (?,?,?,?)", (mid, blob, s._scheme(3), "2026-01-01T00:00:00Z"))
    c.commit()


def _vectores(s, mid):
    c = s._db()
    fila = c.execute("SELECT vec FROM memories WHERE id=?", (mid,)).fetchone()
    sombra = c.execute("SELECT COUNT(*) FROM memory_vec_shadow WHERE mem_id=?", (mid,)).fetchone()[0]
    return fila, sombra


def test_olvidar_elimina_fila_vector_e_indice_paralelo(store):
    a, b = _add(store, "mi gato se llama canario-olvido-15"), _add(store, "vivo en una ciudad costera canario-otro-15")
    _con_vector(store, a)
    _con_vector(store, b, (0.0, 1.0, 0.0))
    assert _vectores(store, a)[1] == 1
    assert asyncio.run(store.delete(a)) is True
    fila, sombra = _vectores(store, a)
    assert fila is None and sombra == 0                                      # ni texto ni vector ni sombra
    assert _vectores(store, b)[0] is not None and _vectores(store, b)[1] == 1  # el otro sigue intacto


def test_olvidar_por_frase_tambien_quita_el_vector(store):
    a = _add(store, "me gusta el pomelo canario-fm-15")
    _con_vector(store, a)
    res = asyncio.run(store.forget_matching("pomelo"))
    assert res["borrados"] + res["reescritos"] >= 1
    fila, sombra = _vectores(store, a)
    assert sombra == 0 and (fila is None or fila["vec"] is None)


def test_vector_index_remove_deja_de_devolver_la_clave():
    for ix in (BruteForceIndex(3, use_numpy=False), BruteForceIndex(3), make_index(3)):
        ix.add("a", [1, 0, 0]); ix.add("b", [0, 1, 0])
        assert ix.search([1, 0, 0], k=2)[0][0] == "a"
        ix.remove("a"); ix.remove("a")                                     # idempotente
        assert len(ix) == 1 and [k for k, _ in ix.search([1, 0, 0], k=5)] == ["b"]


def test_ttl_purge_expired_borra_lo_caducado_con_su_vector(store):
    viejo = _add(store, "esta semana prefiero te verde canario-ttl-1", expires_at="2020-01-01T00:00:00Z")
    futuro = _add(store, "este año voy a estudiar canario-ttl-2", expires_at="2999-01-01T00:00:00Z")
    sin_ttl = _add(store, "dato permanente canario-ttl-3")
    for m in (viejo, futuro, sin_ttl):
        _con_vector(store, m)
    n = asyncio.run(purge_expired(store))
    assert n == 1
    assert _vectores(store, viejo) == (None, 0)                              # fuera de la fila y del índice paralelo
    for m in (futuro, sin_ttl):
        assert _vectores(store, m)[0] is not None and _vectores(store, m)[1] == 1
    assert asyncio.run(purge_expired(store)) == 0                            # idempotente


def test_ttl_respeta_el_reloj_inyectado(store):
    m = _add(store, "hasta el viernes canario-ttl-4", expires_at="2026-06-01T00:00:00Z")
    antes = time.mktime(time.strptime("2026-05-31", "%Y-%m-%d"))
    despues = time.mktime(time.strptime("2026-06-02", "%Y-%m-%d"))
    assert asyncio.run(purge_expired(store, now=antes)) == 0
    assert _vectores(store, m)[0] is not None or store._db().execute("SELECT 1 FROM memories WHERE id=?", (m,)).fetchone()
    assert asyncio.run(purge_expired(store, now=despues)) == 1
    assert store._db().execute("SELECT 1 FROM memories WHERE id=?", (m,)).fetchone() is None


def test_purga_programada_registrada_y_respeta_lo_no_caducado(store):
    from app.core import periodic
    from app.memory import vector_index as VI
    viejo = _add(store, "caducado canario-prog-1", expires_at="2020-01-01T00:00:00Z")
    futuro = _add(store, "vigente canario-prog-2", expires_at="2999-01-01T00:00:00Z")
    sin_ttl = _add(store, "permanente canario-prog-3")
    app = type("A", (), {"state": type("S", (), {"memory_store": store})()})()

    async def sin_dormir(_s):
        return None
    periodic._STATS.pop(VI.PURGE_TASK, None)
    asyncio.run(VI.purge_loop(app, startup_delay_s=1, every_s=1, max_daily_runs=1, sleep=sin_dormir))
    st = periodic.stats()[VI.PURGE_TASK]
    assert st["runs"] == 2 and st["errors"] == 0 and "total_ms" in st          # coste visible en periodic.stats()
    q = lambda m: store._db().execute("SELECT 1 FROM memories WHERE id=?", (m,)).fetchone()
    assert q(viejo) is None and q(futuro) and q(sin_ttl)
    assert VI.PURGE_EVERY_S == 86400.0 and VI.PURGE_STARTUP_DELAY_S > 0


def test_start_purge_task_crea_tarea_de_fondo(store):
    from app.memory import vector_index as VI

    async def main():
        app = type("A", (), {"state": type("S", (), {"memory_store": store})()})()
        t = VI.start_purge_task(app)
        assert not t.done()                                                    # espera el retardo: no bloquea el arranque
        t.cancel()
        await asyncio.gather(t, return_exceptions=True)
    asyncio.run(main())
