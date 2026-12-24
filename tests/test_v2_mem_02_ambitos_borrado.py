"""V2-MEM-02 (maestro ver4.2): A no ve B, tombstones tras restaurar una copia, copia de seguridad sin lo borrado, incógnito."""
import asyncio
import shutil
import sqlite3
import types
from pathlib import Path

import pytest

from app.memory import store as S


def _mk(tmp_path):
    s = S.SemanticMemoryStore(db_path=str(tmp_path / "m.db"), ollama_url="http://127.0.0.1:1")

    async def sin_vec(texts, kind="document"):
        return [None for _ in texts]
    s.embed.embed_batch = sin_vec
    return s


@pytest.fixture
def store(tmp_path):
    s = _mk(tmp_path)
    yield s
    s.close()


def _add(s, t, scope=None):
    i = asyncio.run(s.add_fact(t, decide=False))
    if scope:
        s._db().execute("UPDATE memories SET scope=? WHERE id=?", (scope, i))
        s._db().commit()
        s._touch()
    return i


def _ids(res):
    return {r["id"] for r in res}


def test_a_no_ve_b_en_la_busqueda(store):
    g = _add(store, "zafiro global compartido")
    a = _add(store, "zafiro del proyecto alfa", "project:A")
    b = _add(store, "zafiro del proyecto beta", "project:B")
    q = "zafiro"
    assert _ids(asyncio.run(store.search(q, k=10))) == {g}                              # sin ámbito: solo lo global
    assert _ids(asyncio.run(store.search(q, k=10, scope="project:A"))) == {g, a}
    assert _ids(asyncio.run(store.search(q, k=10, scope="project:B"))) == {g, b}
    assert _ids(asyncio.run(store.search(q, k=10, scope="only:project:A"))) == {a}


def _snapshot(s, tmp_path):
    s.maybe_backup(force=True)
    dst = tmp_path / "snap.db"
    shutil.copy2(s._backup_path(), dst)
    return dst


def _restaurar(s, snap, tmp_path):
    ruta = s.db_path
    s.close()
    for suf in ("", "-wal", "-shm"):
        Path(ruta + suf).unlink(missing_ok=True)
    shutil.copy2(snap, ruta)
    return _mk(tmp_path)


def test_borrar_no_deja_contenido_en_la_copia_y_resiste_restaurar_una_copia_vieja(store, tmp_path):
    keep = _add(store, "dato que se queda canario-keep")
    borrar = _add(store, "dato borrado canario-privado-777")
    snap = _snapshot(store, tmp_path)                       # copia anterior al borrado (p. ej. un backup viejo del usuario)
    assert asyncio.run(store.delete(borrar))
    bak = sqlite3.connect(str(store._backup_path()))        # la copia interna se refresca: sin el contenido borrado
    try:
        assert bak.execute("SELECT COUNT(*) FROM memories WHERE content LIKE '%canario-privado-777%'").fetchone()[0] == 0
    finally:
        bak.close()
    s2 = _restaurar(store, snap, tmp_path)
    try:
        assert borrar not in _ids(asyncio.run(s2.search("canario-privado-777", k=5)))
        assert borrar not in {r["id"] for r in asyncio.run(s2.list_all(include_superseded=True))}
        assert keep in {r["id"] for r in asyncio.run(s2.list_all())}
    finally:
        s2.close()


def test_clear_con_tombstones_y_undo_retira_el_tombstone(store, tmp_path):
    a = _add(store, "uno canario-a")
    b = _add(store, "dos canario-b")
    snap = _snapshot(store, tmp_path)
    asyncio.run(store.clear())
    s2 = _restaurar(store, snap, tmp_path)
    try:
        assert asyncio.run(s2.list_all(include_superseded=True)) == []
        n = _add(s2, "nuevo tras limpiar")
        assert [r["id"] for r in asyncio.run(s2.list_all())] == [n]
        asyncio.run(s2.delete(n))
        assert s2.undo(s2.history(1)[0]["id"]) is True       # deshacer el borrado devuelve el dato...
    finally:
        s2.close()
    s3 = _mk(tmp_path)
    try:
        assert n in {r["id"] for r in asyncio.run(s3.list_all())}      # ...y el reinicio no lo vuelve a borrar
    finally:
        s3.close()
    assert a and b


def test_incognito_defensa_en_profundidad_en_la_extraccion():
    from app.memory.turn import extract_after_turn

    class Perfil:
        def upsert_fact(self, *a, **k):
            raise AssertionError("incógnito no debe guardar en el perfil")

    class Almacen:
        async def save(self, *a, **k):
            raise AssertionError("incógnito no debe guardar en el almacén")
    state = types.SimpleNamespace(memory_profile=Perfil(), memory_store=Almacen())
    r = asyncio.run(extract_after_turn(state, types.SimpleNamespace(), "recuerda que mi canario secreto es 4242", incognito=True))
    assert r is None
