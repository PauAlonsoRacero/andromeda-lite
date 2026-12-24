"""POST-MEM-02 / RET-02 (maestro ver4.2 + DECISIONES): memory_log caduca a 30 días y se vacía al purgar; vectores de proyecto
por proyecto y purgados al borrar; la restauración no resucita lo borrado (huella de texto)."""
import asyncio
import json
import sqlite3
import time
from array import array

import pytest

from app.core import project_rag as pr
from app.memory import embeddings as emb
from app.memory import store as S


@pytest.fixture
def store(tmp_path):
    s = S.SemanticMemoryStore(db_path=str(tmp_path / "m.db"), ollama_url="http://127.0.0.1:1")

    async def sin_vec(texts, kind="document"):
        return [None for _ in texts]
    s.embed.embed_batch = sin_vec
    yield s
    s.close()


def _add(s, t):
    return asyncio.run(s.add_fact(t, decide=False))


def test_el_registro_caduca_a_los_30_dias(store):
    a = _add(store, "recuerdo viejo canario-log-1")
    asyncio.run(store.delete(a))
    assert any(h["op"] == "delete" for h in store.history())
    c = store._db()
    c.execute("UPDATE memory_log SET ts=?", (time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 31 * 86400)),))
    c.commit()
    assert store.history() == []                                   # al leer ya no está
    assert c.execute("SELECT COUNT(*) FROM memory_log").fetchone()[0] == 0
    b = _add(store, "recuerdo reciente canario-log-2")
    asyncio.run(store.delete(b))
    assert "delete" in [h["op"] for h in store.history()]         # lo reciente sigue pudiendo deshacerse
    assert store.undo(next(h["id"] for h in store.history() if h["op"] == "delete")) is True


def test_caduca_tambien_al_abrir_aunque_no_se_escriba(tmp_path):
    ruta = str(tmp_path / "m.db")
    s = S.SemanticMemoryStore(db_path=ruta, ollama_url="http://127.0.0.1:1")
    s.close()
    con = sqlite3.connect(ruta)
    con.execute("INSERT INTO memory_log (ts, op, mem_id, detail) VALUES ('2020-01-01T00:00:00Z','delete','x','{\"content\":\"canario-viejo\"}')")
    con.commit()
    con.close()
    s2 = S.SemanticMemoryStore(db_path=ruta, ollama_url="http://127.0.0.1:1")
    try:
        assert s2._db().execute("SELECT COUNT(*) FROM memory_log").fetchone()[0] == 0
    finally:
        s2.close()


def test_purge_vacia_el_registro_de_lo_purgado_pero_no_el_resto(store):
    a = _add(store, "dato a purgar canario-purga-9")
    b = _add(store, "dato borrado normal canario-keep")
    asyncio.run(store.delete(b))
    assert asyncio.run(store.purge(lambda c: "canario-purga-9" in c)) == 1
    detalles = json.dumps(store.history())
    assert "canario-purga-9" not in detalles                       # sin texto purgado en el registro
    assert any(h["mem_id"] == b for h in store.history())          # el borrado normal conserva su deshacer
    assert a in store._tomb_load()                                 # el tombstone (solo id) sí queda


def test_clear_vacia_el_registro(store):
    _add(store, "uno")
    _add(store, "dos")
    assert asyncio.run(store.clear()) == 2
    assert store.history() == []


def test_restaurar_por_importacion_no_resucita_lo_borrado(store):
    a = _add(store, "preferencia borrada canario-ret-02")
    asyncio.run(store.delete(a))
    assert store.is_tombstoned_text("Preferencia  BORRADA, canario-ret-02!")
    assert asyncio.run(store.add_fact("preferencia borrada canario-ret-02", decide=False, by="restauración")) == ""
    assert asyncio.run(store.search("canario-ret-02", k=5)) == []
    # el usuario sí puede volver a escribirlo a mano (no es una restauración)
    assert asyncio.run(store.add_fact("preferencia borrada canario-ret-02", decide=False)) != ""


def test_deshacer_un_borrado_retira_la_huella_de_texto(store):
    a = _add(store, "dato deshecho canario-undo")
    asyncio.run(store.delete(a))
    assert store.undo(store.history()[0]["id"]) is True
    assert not store.is_tombstoned_text("dato deshecho canario-undo")
    assert a not in store._tomb_load()


def test_el_archivo_de_tombstones_no_contiene_contenido(store):
    a = _add(store, "secreto-legible-canario-777")
    asyncio.run(store.delete(a))
    crudo = store._tomb_path().read_text(encoding="utf-8")
    assert "secreto-legible" not in crudo and "canario-777" not in crudo


# ── vectores de proyecto ────────────────────────────────────────────────────
def _vec(x):
    return array("f", [x, 1.0, 0.0])


def test_vectores_por_proyecto_no_se_comparten_y_se_purgan(tmp_path):
    c = pr.VectorCache(tmp_path / "v.db")
    try:
        blob = emb.pack(_vec(0.5))
        c.put_many([("sha1", "esq", blob)], "A")
        c.put_many([("sha1", "esq", blob)], "B")
        assert set(c.get_many(["sha1"], "esq", "A")) == {"sha1"}
        assert c.get_many(["sha1"], "esq", "C") == {}              # otro proyecto no ve vectores ajenos
        assert c.purge_project("A") == 1
        assert c.get_many(["sha1"], "esq", "A") == {} and set(c.get_many(["sha1"], "esq", "B")) == {"sha1"}
        assert c.purge_project("A") == 0                           # idempotente
    finally:
        c.close()


def test_tabla_global_antigua_se_elimina(tmp_path):
    ruta = tmp_path / "v.db"
    con = sqlite3.connect(ruta)
    con.execute("CREATE TABLE chunk_vecs (sha TEXT, scheme TEXT, vec BLOB, PRIMARY KEY (sha, scheme))")
    con.execute("INSERT INTO chunk_vecs VALUES ('x','e',x'00')")
    con.commit()
    con.close()
    c = pr.VectorCache(ruta)
    try:
        assert c._db.execute("SELECT name FROM sqlite_master WHERE name='chunk_vecs'").fetchone() is None
    finally:
        c.close()


def test_borrar_archivo_o_proyecto_purga_sus_vectores(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    from app.core import project_store as ps
    from app.core import projects as pj
    pj.save_file("proyecto-1", "a.md", b"# hola\ntexto")
    pj.save_file("proyecto-2", "b.md", b"# otro\ntexto")
    c = pr.cache_for(tmp_path)
    blob = emb.pack(_vec(0.1))
    c.put_many([("s", "e", blob)], "proyecto-1")
    c.put_many([("s", "e", blob)], "proyecto-2")
    assert pj.delete_path("proyecto-1", "a.md") is True
    assert c.count("proyecto-1") == 0 and c.count("proyecto-2") == 1         # solo el proyecto afectado
    c.put_many([("s", "e", blob)], "proyecto-1")
    ps.delete("proyecto-1")
    assert c.count("proyecto-1") == 0 and c.count("proyecto-2") == 1
    assert pj.delete_path("proyecto-1", "no-existe.md") is False        # borrar lo inexistente no purga a nadie
    assert c.count("proyecto-2") == 1
    pr._CACHES.clear()
    c.close()


def test_rank_usa_el_pid_y_solo_reembebe_el_fragmento_cambiado(tmp_path):
    """POST-RAG-01: cambiar un documento actualiza solo el material afectado (caché por huella de fragmento)."""
    class Cliente:
        model = "m"
        embedded: list = []

        def available(self):
            return True

        async def embed_one(self, t, kind="document"):
            return array("f", [1.0, 0.0, 0.0])

        async def embed_batch(self, ts, kind="document"):
            self.embedded.extend(ts)
            return [array("f", [1.0, 0.0, 0.0]) for _ in ts]

    cli, c = Cliente(), pr.VectorCache(tmp_path / "v.db")
    try:
        a = [pr.Chunk("a.md", "", "alfa texto uno", 1, 1), pr.Chunk("b.md", "", "beta texto dos", 1, 1)]
        asyncio.run(pr.rank_with_embeddings(a, "texto", cli, c, pid="P"))
        assert len(cli.embedded) == 2
        cli.embedded.clear()
        b = [a[0], pr.Chunk("b.md", "", "beta texto CAMBIADO", 1, 1)]
        asyncio.run(pr.rank_with_embeddings(b, "texto", cli, c, pid="P"))
        assert cli.embedded == ["beta texto CAMBIADO"]             # solo el afectado
        cli.embedded.clear()
        asyncio.run(pr.rank_with_embeddings(a, "texto", cli, c, pid="OTRO"))
        assert len(cli.embedded) == 2                              # otro proyecto no reutiliza vectores ajenos
    finally:
        c.close()


def test_pdf_sin_texto_util_no_genera_fragmentos():
    assert pr.split_chunks("scan.md", "  \n\n  \n") == []
