"""§4.6 / §4.17 — memoria v1.2: vectores BLOB, lotes, esquemas, ranking híbrido, hechos con versión (F12, F20, F55, F56)."""
import asyncio
import calendar
import json
import math
import random
import sqlite3
import time

import pytest

from app.memory import embeddings as emb
from app.memory import ranking as rk
from app.memory import store as S


def run(c):
    return asyncio.run(c)


def hash_vec(text, dim=64):
    import hashlib
    v = [0.0] * dim
    for w in rk.tokens(text):
        h = int(hashlib.md5(w[:6].encode()).hexdigest(), 16)
        v[h % dim] += 1.0 if (h >> 8) & 1 else -1.0
    return v


class Fake:
    """Sustituye al modelo de embeddings y cuenta las peticiones."""
    def __init__(self, store, dim=64, enabled=True):
        self.calls, self.dim, self.enabled = [], dim, enabled
        store.embed.embed_batch = self._batch

    async def _batch(self, texts, kind="document"):
        self.calls.append((list(texts), kind))
        return [emb.normalize(hash_vec(t, self.dim)) if self.enabled else None for t in texts]


@pytest.fixture
def store(tmp_path):
    s = S.SemanticMemoryStore(db_path=str(tmp_path / "memory.db"), ollama_url="http://127.0.0.1:1")
    yield s
    s.close()


# ── vectores: BLOB float32 normalizado ──────────────────────────────────────
def test_pack_unpack_es_float32_normalizado():
    b = emb.pack([3.0, 4.0])
    assert len(b) == 8                                    # 2 × 4 bytes, no JSON
    v = emb.unpack(b)
    assert math.isclose(math.sqrt(sum(x * x for x in v)), 1.0, rel_tol=1e-6)
    assert emb.unpack(b"123") is None and emb.unpack(None) is None      # BLOB roto: se ignora
    assert emb.normalize([]) is None


def test_blob_pesa_mucho_menos_que_el_json():
    v = [random.uniform(-1, 1) for _ in range(768)]
    assert len(emb.pack(v)) == 3072 and len(json.dumps(v)) > 2 * 3072 * 0.9


def test_el_esquema_incluye_modelo_dimension_y_prefijos():
    assert emb.scheme_for("nomic-embed-text:latest", 768) == "nomic-embed-text|768|nomic-prefix-v1"
    assert emb.scheme_for("bge-m3", 1024) == "bge-m3|1024|none"
    assert emb.scheme_for("qwen3-embedding:0.6b", 1024) != emb.scheme_for("bge-m3", 1024)


def test_modelo_por_prioridad_y_nomic_el_ultimo():
    assert emb.choose_model(["nomic-embed-text:latest", "bge-m3:latest"]) == "bge-m3:latest"
    assert emb.choose_model(["llama3:8b", "nomic-embed-text"]) == "nomic-embed-text"
    assert emb.choose_model(["llama3:8b"]) is None
    assert emb.choose_model(["bge-m3", "nomic-embed-text"], forced="nomic-embed-text") == "nomic-embed-text"
    assert emb.choose_model(["bge-m3"], forced="no-instalado") is None


def test_prefijos_por_modelo_en_tabla_no_en_if():
    assert emb.spec_for("nomic-embed-text:latest").query_prefix == "search_query: "
    assert emb.spec_for("bge-m3").query_prefix == ""
    assert emb.spec_for("modelo-desconocido").doc_prefix == ""          # desconocido → sin prefijos (seguro)


# ── F20: /api/embed por lotes ───────────────────────────────────────────────
def test_embed_batch_hace_una_sola_peticion_con_input_lista(monkeypatch):
    import httpx
    vistas = []

    class R:
        status_code = 200
        text = ""
        def raise_for_status(self): pass
        def json(self): return {"embeddings": [[3.0, 4.0], [1.0, 0.0], [0.0, 2.0]]}

    class C:
        is_closed = False
        async def post(self, url, json=None, timeout=None):
            vistas.append((url, json))
            return R()
    monkeypatch.setattr(emb, "_http", lambda: C())
    c = emb.EmbedClient("http://x:11434", "nomic-embed-text")
    out = run(c.embed_batch(["uno", "dos", "tres"], "document"))
    assert len(vistas) == 1 and vistas[0][0].endswith("/api/embed")
    assert vistas[0][1]["input"] == ["search_document: uno", "search_document: dos", "search_document: tres"]
    assert vistas[0][1]["options"]["num_ctx"] == 2048
    assert len(out) == 3 and math.isclose(sum(x * x for x in out[0]), 1.0, rel_tol=1e-5)
    del httpx


def test_embed_batch_cae_a_api_embeddings_en_servidores_antiguos(monkeypatch):
    urls = []

    class R:
        def __init__(self, st, body, txt=""):
            self.status_code, self._b, self.text = st, body, txt
        def raise_for_status(self): pass
        def json(self): return self._b

    class C:
        is_closed = False
        async def post(self, url, json=None, timeout=None):
            urls.append(url)
            if url.endswith("/api/embed"):
                return R(404, {}, "404 page not found")               # endpoint inexistente, NO modelo ausente
            return R(200, {"embedding": [1.0, 0.0]})
    monkeypatch.setattr(emb, "_http", lambda: C())
    c = emb.EmbedClient("http://x:11434")
    out = run(c.embed_batch(["a", "b"]))
    assert len(out) == 2 and all(o is not None for o in out)
    assert urls.count("http://x:11434/api/embeddings") == 2 and c.batch_supported is False


def test_modelo_ausente_abre_el_circuito_y_no_insiste(monkeypatch):
    n = []

    class R:
        status_code = 404
        text = '{"error":"model \\"x\\" not found"}'
        def raise_for_status(self): pass

    class C:
        is_closed = False
        async def post(self, *a, **k):
            n.append(1)
            return R()
    monkeypatch.setattr(emb, "_http", lambda: C())
    c = emb.EmbedClient("http://x")
    assert run(c.embed_batch(["a"])) == [None]
    assert run(c.embed_batch(["a"])) == [None] and len(n) == 1


def test_backfill_usa_lotes(store):
    f = Fake(store, enabled=False)
    for i in range(70):
        run(store.add_fact(f"dato número {i} sobre badalona", decide=False))
    f.enabled = True
    f.calls.clear()
    n = run(store.backfill_embeddings(batch=32))
    assert n == 70 and [len(c[0]) for c in f.calls] == [32, 32, 6]      # 3 peticiones, no 70
    assert store.stale_count() == 0


# ── migración desde 1.1.x (JSON en TEXT → BLOB) ─────────────────────────────
def test_migracion_convierte_json_a_blob_sin_perder_datos(tmp_path):
    p = tmp_path / "memory.db"
    c = sqlite3.connect(p)
    c.execute(S._BASE_SCHEMA)
    c.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
    c.execute("INSERT INTO meta VALUES ('embed_scheme', 'nomic-prefix-v1')")
    c.execute("INSERT INTO memories VALUES ('a','vivo en badalona',?,'chat','general',0.5,'2026-01-01T00:00:00Z',NULL,0)",
              (json.dumps([3.0, 4.0]),))
    c.execute("INSERT INTO memories VALUES ('b','sin vector','[]','chat','general',0.5,'2026-01-02T00:00:00Z',NULL,0)")
    c.commit(); c.close()
    s = S.SemanticMemoryStore(db_path=str(p))
    try:
        assert not s.degraded
        r = s._db().execute("SELECT id, vec, vec_scheme, embedding FROM memories ORDER BY id").fetchall()
        assert len(r[0]["vec"]) == 8 and r[0]["vec_scheme"] == "nomic-embed-text|2|nomic-prefix-v1" and r[0]["embedding"] == ""
        assert r[1]["vec"] is None
        assert s._db().execute("PRAGMA user_version").fetchone()[0] == 4
        assert (tmp_path / "backups").exists()                          # copia previa de la migración
        assert {x["content"] for x in run(s.list_all())} == {"vivo en badalona", "sin vector"}
    finally:
        s.close()


def test_vectores_de_otro_modo_quedan_pendientes_no_se_mezclan(tmp_path):
    p = tmp_path / "memory.db"
    c = sqlite3.connect(p)
    c.execute(S._BASE_SCHEMA)
    c.execute("INSERT INTO memories VALUES ('a','vivo en badalona',?,'chat','general',0.5,'2026-01-01T00:00:00Z',NULL,0)",
              (json.dumps([1.0, 0.0]),))                                 # sin meta embed_scheme → modo desconocido
    c.commit(); c.close()
    s = S.SemanticMemoryStore(db_path=str(p))
    try:
        assert s._db().execute("SELECT vec_scheme FROM memories").fetchone()[0].startswith("legacy-noprefix")
    finally:
        s.close()


# ── ranking: híbrido, palabras (no subcadenas), abstención ──────────────────
def test_busca_palabras_no_subcadenas(store):
    Fake(store, enabled=False)
    run(store.add_fact("Mi casamiento fue en junio", decide=False))
    run(store.add_fact("La casa de mis abuelos está en Girona", decide=False))
    r = run(store.search("casa", k=3))
    assert [x["content"] for x in r] == ["La casa de mis abuelos está en Girona"]       # antes «casa» casaba con «casamiento»


def test_flexion_reunion_reuniones(store):
    Fake(store, enabled=False)
    run(store.add_fact("Tengo muchas reuniones los lunes", decide=False))
    assert run(store.search("¿cuándo es la reunión?", k=2))


def test_abstencion_sin_palabras_ni_semantica(store):
    Fake(store)
    for t in ("Me gusta el color negro", "Vivo en Badalona", "Mi gato se llama Pixel"):
        run(store.add_fact(t, decide=False))
    assert run(store.search("¿Qué puedes hacer?", k=3)) == []
    assert run(store.search("Escribe un poema sobre el mar", k=3)) == []


def test_fusion_por_posicion_no_mezcla_escalas():
    f = rk.rrf([[2, 0, 1], [0, 2]])
    assert f[0] == pytest.approx(1 / 62 + 1 / 61) and f[2] > f[1]


def test_la_importancia_no_depende_de_la_longitud():
    assert rk.importance_factor(0.5) == pytest.approx(1.0)
    assert rk.importance_factor(1.0) > rk.importance_factor(0.2)
    assert not hasattr(S.SemanticMemoryStore, "_estimate_importance")      # F55: ya no se deduce de la respuesta del asistente


def test_antiguedad_es_un_prior_suave_nunca_descarta():
    assert rk.recency_factor(0) == pytest.approx(1.0) and rk.recency_factor(3650) > 0.84


def test_filtro_por_categoria(store):
    Fake(store, enabled=False)
    a = run(store.add_fact("dato de trabajo en aritex", category="trabajo", decide=False))
    run(store.add_fact("dato personal sobre aritex", category="personal", decide=False))
    assert [x["id"] for x in run(store.search("aritex", category="trabajo"))] == [a]


def test_blob_roto_se_salta_sin_romper(store):
    Fake(store)
    ok = run(store.add_fact("recuerdo valido sobre aritex", decide=False))
    mal = run(store.add_fact("recuerdo roto sobre aritex", decide=False))
    c = store._db(); c.execute("UPDATE memories SET vec=? WHERE id=?", (b"123", mal)); c.commit(); store._touch()
    ids = [x["id"] for x in run(store.search("aritex", k=5))]
    assert ok in ids and mal in ids                                       # el roto sigue encontrándose por palabras


def test_dimensiones_distintas_no_se_comparan(store):
    f = Fake(store, dim=32)
    run(store.add_fact("texto sin relación alguna", decide=False))
    f.dim = 64
    assert run(store.search("otra cosa distinta", k=3)) == []


def test_no_se_mezclan_modelos_distintos(store):
    Fake(store)
    mid = run(store.add_fact("vivo en badalona", decide=False))
    sch = store._db().execute("SELECT vec_scheme FROM memories WHERE id=?", (mid,)).fetchone()[0]
    assert sch == "nomic-embed-text|64|nomic-prefix-v1"
    store.embed.model = "bge-m3"                                         # cambia el modelo: el vector viejo ya no es comparable
    r = run(store.search("badalona", k=3))
    assert [x["id"] for x in r] == [mid]                                 # por palabras sí; por coseno no (esquema distinto)
    assert store.stale_count() == 0 or store.stale_count() == 1


def test_segunda_busqueda_no_relee_la_base(store, monkeypatch):
    Fake(store)
    for i in range(40):
        run(store.add_fact(f"recuerdo {i} sobre badalona y python", decide=False))
    run(store.search("badalona"))
    lecturas = []
    real = store._load
    monkeypatch.setattr(store, "_load", lambda: (lecturas.append(1), real())[1])
    cn = store._db()
    ejecutadas = []
    cn.set_trace_callback(lambda q: ejecutadas.append(q) if q.lstrip().upper().startswith("SELECT ID, CONTENT") else None)
    run(store.search("python")); run(store.search("badalona"))
    cn.set_trace_callback(None)
    assert ejecutadas == []                                              # todo sale de la caché en memoria


def test_cambio_externo_invalida_la_cache(store, tmp_path):
    Fake(store, enabled=False)
    run(store.add_fact("dato uno sobre aritex", decide=False))
    assert len(run(store.search("aritex"))) == 1
    otro = sqlite3.connect(store.db_path)                                # otro proceso escribe
    otro.execute("INSERT INTO memories (id, content, embedding, created_at) VALUES ('x','dato dos sobre aritex','','2026-01-01T00:00:00Z')")
    otro.commit(); otro.close()
    assert len(run(store.search("aritex"))) == 2


# ── hechos: duplicado / actualiza / deshacer ────────────────────────────────
def test_duplicado_no_se_guarda_dos_veces(store):
    Fake(store, enabled=False)
    a = run(store.add_fact("Vivo en Badalona"))
    b = run(store.add_fact("vivo en badalona."))
    assert a == b and len(run(store.list_all())) == 1


def test_actualizar_deja_el_viejo_con_valid_until_y_fuera_del_ranking(store):
    Fake(store, enabled=False)
    old = run(store.add_fact("Vivo en Badalona", created_at="2026-01-01T00:00:00Z"))
    new = run(store.add_fact("Ahora vivo en Barcelona, me mudé hace un mes", created_at="2026-09-01T00:00:00Z"))
    r = run(store.search("¿dónde vivo?", k=3))
    assert [x["id"] for x in r] == [new]
    fila = store._db().execute("SELECT valid_until, superseded_by FROM memories WHERE id=?", (old,)).fetchone()
    assert fila["valid_until"] == "2026-09-01T00:00:00Z" and fila["superseded_by"] == new
    assert {x["id"] for x in run(store.list_all(include_superseded=True))} == {old, new}      # nada se borra en silencio
    assert [x["id"] for x in run(store.search("dónde vivo", k=3, include_history=True))][:1] == [new]


def test_deshacer_una_actualizacion_restaura_el_viejo(store):
    Fake(store, enabled=False)
    old = run(store.add_fact("Invierto 300 euros al mes"))
    run(store.add_fact("Ahora invierto 500 euros al mes"))
    ent = next(h for h in store.history() if h["op"] == "supersede")
    assert store.undo(ent["id"]) and not store.undo(ent["id"])           # una vez
    assert [x["id"] for x in run(store.list_all())] == [old]


def test_borrar_se_registra_y_se_puede_deshacer(store):
    Fake(store, enabled=False)
    a = run(store.add_fact("Mi gato se llama Pixel"))
    run(store.delete(a))
    assert run(store.list_all()) == []
    ent = next(h for h in store.history() if h["op"] == "delete")
    assert store.undo(ent["id"]) and run(store.list_all())[0]["content"] == "Mi gato se llama Pixel"


def test_sin_senal_de_cambio_las_contradicciones_conviven(store):
    Fake(store, enabled=False)
    run(store.add_fact("Mi color favorito es el azul"))
    run(store.add_fact("Mi color favorito es el rojo"))
    assert len(run(store.list_all())) == 2                               # no se borra nada por una sospecha


def test_decider_externo_sustituye_a_la_heuristica(store):
    Fake(store, enabled=False)
    old = run(store.add_fact("Trabajo en una tienda"))
    new = run(store.add_fact("Trabajo en Aritex", decider=lambda t, v: ("update", v[0]["id"]) if v else ("new", None)))
    assert [x["id"] for x in run(store.list_all())] == [new] and old != new


# ── tiempo ──────────────────────────────────────────────────────────────────
NOW = float(calendar.timegm(time.strptime("2026-10-19", "%Y-%m-%d")))      # lunes 00:00 UTC


@pytest.mark.parametrize("q, dias_atras, dentro", [
    ("¿Qué decidí ayer?", 1, True), ("¿Qué decidí ayer?", 3, False),
    ("la semana pasada", 5, True), ("la semana pasada", 40, False),
    ("el mes pasado", 35, True), ("el mes passat", 3, False),
    ("hace dos semanas", 14, True), ("fa dues setmanes", 4, False),
    ("what did we do last week", 4, True), ("hace unos días", 4, True),
    ("en septiembre", 40, True), ("a setembre", 70, False),
    ("el cap de setmana passat", 2, True),
])
def test_expansion_temporal(q, dias_atras, dentro):
    tr = rk.time_range(q, NOW)
    assert tr is not None and tr.contains(NOW - dias_atras * 86400) is dentro, q


def test_sin_tiempo_en_la_consulta_no_hay_rango():
    assert rk.time_range("¿Qué lenguaje uso?", NOW) is None


def test_consulta_temporal_prioriza_el_rango(store):
    Fake(store, enabled=False)
    run(store.add_fact("Quedamos en revisar el backlog", created_at="2026-10-13T10:00:00Z"))
    run(store.add_fact("Hablamos de la inversión mensual", created_at="2026-09-09T10:00:00Z"))
    r = run(store.search("¿Qué comentamos la semana pasada?", k=3, now=NOW))
    assert r and r[0]["content"] == "Quedamos en revisar el backlog"


# ── copia de seguridad y corrupción ─────────────────────────────────────────
def test_la_copia_no_se_hace_tras_cada_guardado(store, monkeypatch):
    Fake(store, enabled=False)
    n = []
    real = store._db().backup if False else None
    del real
    orig = S.SemanticMemoryStore.maybe_backup

    def contar(self, force=False):
        r = orig(self, force)
        if r:
            n.append(1)
        return r
    monkeypatch.setattr(S.SemanticMemoryStore, "maybe_backup", contar)
    for i in range(20):
        run(store.add_fact(f"recuerdo distinto número {i} con palabras únicas{i}", decide=False))
    assert len(n) == 0                                                   # F12: antes 20 copias completas de la DB
    assert store.maybe_backup(force=True) and store._backup_path().exists()


def test_la_copia_es_consistente_con_connection_backup(store):
    Fake(store, enabled=False)
    run(store.add_fact("dato para la copia", decide=False))
    assert store.maybe_backup(force=True)
    c = sqlite3.connect(store._backup_path())
    try:
        assert c.execute("PRAGMA quick_check").fetchone()[0] == "ok"
        assert c.execute("SELECT COUNT(*) FROM memories").fetchone()[0] == 1
    finally:
        c.close()


def test_base_corrupta_se_restaura_de_la_copia(tmp_path):
    p = tmp_path / "memory.db"
    s = S.SemanticMemoryStore(db_path=str(p))
    Fake(s, enabled=False)
    run(s.add_fact("dato importante", decide=False))
    assert s.maybe_backup(force=True)
    s.close()
    p.write_bytes(b"esto no es sqlite" * 100)
    for suf in ("-wal", "-shm"):
        (tmp_path / f"memory.db{suf}").unlink(missing_ok=True)
    s2 = S.SemanticMemoryStore(db_path=str(p))
    try:
        assert [x["content"] for x in run(s2.list_all())] == ["dato importante"]
    finally:
        s2.close()


# ── exportar ────────────────────────────────────────────────────────────────
def test_exportar_json_y_markdown_incluye_lo_sustituido(store):
    Fake(store, enabled=False)
    run(store.add_fact("Vivo en Badalona", created_at="2026-01-01T00:00:00Z"))
    run(store.add_fact("Ahora vivo en Barcelona", created_at="2026-09-01T00:00:00Z", origin="extractor"))
    j = json.loads(run(store.export("json")))
    assert len(j["memories"]) == 2 and any(m["valid_until"] for m in j["memories"])
    md = run(store.export("md"))
    assert "sustituido el 2026-09-01" in md and "detectado" in md


# ── rendimiento (a mano: pytest -m slow -s) ─────────────────────────────────
@pytest.mark.slow
def test_5000_recuerdos_768_dim(store):
    rng = random.Random(1)
    base = [rng.uniform(-1, 1) for _ in range(768)]
    c = store._db()
    esquema = store._scheme(768)
    for i in range(5000):
        v = emb.pack([x + rng.uniform(-0.4, 0.4) for x in base])
        c.execute("INSERT INTO memories (id, content, embedding, created_at, vec, vec_scheme) VALUES (?,?,?,?,?,?)",
                  (f"m{i}", f"recuerdo {i} sobre badalona y python", "", "2026-01-01T00:00:00Z", v, esquema))
    c.commit(); store._touch()
    q = emb.normalize([x + rng.uniform(-0.2, 0.2) for x in base])
    t0 = time.perf_counter(); store._rank("badalona python", q, 3, None, 0.55, None, False); frio = time.perf_counter() - t0
    t0 = time.perf_counter()
    for _ in range(5):
        store._rank("badalona python", q, 3, None, 0.55, None, False)
    caliente = (time.perf_counter() - t0) / 5
    print(f"\n5000 recuerdos×768: 1.ª búsqueda {frio * 1000:.0f} ms · siguientes {caliente * 1000:.0f} ms")
    assert caliente < 1.0


# ── API: registro, deshacer, exportar, dry-run de sensibles ─────────────────
def test_api_log_undo_export(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    from fastapi.testclient import TestClient

    from app import create_app
    with TestClient(create_app()) as c:
        st = c.app.state.memory_store
        Fake(st, enabled=False)
        run(st.add_fact("Invierto 300 euros al mes"))
        run(st.add_fact("Ahora invierto 500 euros al mes"))
        log = c.get("/api/memory/log").json()["log"]
        sup = next(h for h in log if h["op"] == "supersede")
        assert c.post(f"/api/memory/log/{sup['id']}/undo").json() == {"undone": True}
        assert c.post(f"/api/memory/log/{sup['id']}/undo").status_code == 404
        r = c.get("/api/memory/export", params={"fmt": "md"})
        assert r.status_code == 200 and "Invierto 300" in r.text and "attachment" in r.headers["content-disposition"]
        assert c.get("/api/memory/export", params={"fmt": "xml"}).status_code == 400
        c.app.state.memory_profile.upsert_fact("nota:x", "Quiero bajar de peso")
        d = c.post("/api/memory/purge-sensitive", json={"dry_run": True}).json()
        assert d["dry_run"] and d["candidates"] == ["Quiero bajar de peso"]
        assert "Quiero bajar de peso" in c.app.state.memory_profile.render()          # el dry-run no borra nada
