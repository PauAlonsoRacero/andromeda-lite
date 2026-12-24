"""QA-10 · migración desde 1.1 con fixture GENERADA por código real (scripts/qa10_fixture_1_1.py), no escrita a mano.

Cubre: forma real (esquema 1.1 de memoria + peticiones del frontend real), migración completa, idempotencia, interrupciones
(parciales y proceso muerto de verdad), datos corruptos, copia previa y retroceso, y el validador de perfiles reales.
Todo en carpetas temporales. Lo que sigue siendo sintético está en docs/dev/qa10-robustez.md."""
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import create_app

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import qa10_fixture_1_1 as fx  # noqa: E402
import qa10_validar_perfil_real as vr  # noqa: E402

CONV_KEY = "andromeda_conversations"


def _app(tmp_path, monkeypatch, name="d"):
    d = tmp_path / name
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(d))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / (name + "ws")))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    return TestClient(create_app()), d


def _perfil(tmp_path, forma="actual", name="d"):
    d = tmp_path / name
    info = fx.construir(d, forma=forma, usar_node=False)          # instantánea: determinista y sin Node
    convs = json.loads((d / "ui_state.json").read_text(encoding="utf-8"))[CONV_KEY]
    return d, convs, info


def _volcado(db: Path, tablas=("conversations", "messages", "attachments")) -> dict:
    c = sqlite3.connect(db)
    try:
        return {t: c.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall() for t in tablas} | {"uv": c.execute("PRAGMA user_version").fetchone()[0]}
    finally:
        c.close()


# ── La fixture es realmente «de 1.1» ─────────────────────────────────────────────────────────────────────────────────────
def test_la_fixture_tiene_la_forma_de_1_1_y_sale_de_codigo_real(tmp_path):
    d, convs, info = _perfil(tmp_path)
    assert not (d / "chats.db").exists()                                          # la 1.1 no tenía chats.db
    assert len(convs) == info["n_conversaciones"] >= 5 and info["n_mensajes"] >= 12
    c = sqlite3.connect(d / "memory.db")
    cols = [r[1] for r in c.execute("PRAGMA table_info(memories)")]
    assert c.execute("PRAGMA user_version").fetchone()[0] == 0                    # sin migraciones: esquema base de 1.1
    assert cols == ["id", "content", "embedding", "source", "category", "importance", "created_at", "accessed_at", "access_count"]
    assert isinstance(json.loads(c.execute("SELECT embedding FROM memories LIMIT 1").fetchone()[0]), list)   # vectores JSON, no BLOB
    assert c.execute("SELECT value FROM meta WHERE key='embed_scheme'").fetchone()[0] == "nomic-prefix-v1"
    c.close()
    # cubre lo que el frontend real genera: adjuntos, error, ramas, proyecto, archivada, no ASCII
    todo = json.dumps(convs, ensure_ascii=False)
    assert "attachments" in todo and '"branches"' in todo and "proyecto-1" in todo and "日本語" in todo
    assert any(c.get("archived") for c in convs)


def test_la_instantanea_sigue_igual_que_lo_que_genera_el_frontend_real_hoy():
    """Si el frontend cambia la forma de lo que guarda, esta prueba avisa de que la instantánea hay que refrescarla."""
    puts, origen = fx.puts_del_frontend(usar_node=True)
    if origen != "node":
        pytest.skip("sin Node o sin frontend/node_modules")
    snap = json.loads(fx.SNAP.read_text(encoding="utf-8"))

    def forma(puts):
        out = {}
        for p in puts:
            if p["key"] == CONV_KEY:
                out[p["key"]] = (sorted({k for c in p["value"] for k in c}), sorted({k for c in p["value"] for m in c["messages"] for k in m}))
            else:
                out[p["key"]] = type(p["value"]).__name__
        return out
    assert forma(puts) == forma(snap)


def test_forma_estricta_solo_conserva_claves_conocidas_de_1_1(tmp_path):
    _, convs, _ = _perfil(tmp_path, forma="estricta")
    assert {k for c in convs for k in c} <= fx.CLAVES_CONV_1_1
    assert {k for c in convs for m in c["messages"] for k in m} <= fx.CLAVES_MSG_1_1


# ── Migración completa ───────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("forma", ["actual", "estricta"])
def test_migracion_desde_1_1_conserva_cada_conversacion_exactamente(tmp_path, monkeypatch, forma):
    d, orig, _ = _perfil(tmp_path, forma)
    with _app(tmp_path, monkeypatch)[0] as c:
        cs = c.app.state.chat_store
        assert not c.app.state.read_only_reason and cs.count() == len(orig)
        assert {x["id"] for x in cs.list_conversations()} == {x["id"] for x in orig}
        for o in orig:
            assert cs.get(o["id"]) == o                                            # objeto idéntico, no solo texto (adjuntos, ramas, metadatos)
        ui = c.get("/api/uistate").json()["state"]
        assert ui["andromeda_theme"] == "dark" and ui["andromeda_custom_instructions"].startswith("Responde siempre")
    copia = next((d / "backups").glob("*ui_state.json"))
    assert json.loads(copia.read_text(encoding="utf-8"))[CONV_KEY] == orig         # copia previa íntegra


def test_migracion_de_memoria_1_1_convierte_vectores_y_no_pierde_recuerdos(tmp_path, monkeypatch):
    d, _, info = _perfil(tmp_path)
    antes = {r[0]: (r[1], r[2]) for r in sqlite3.connect(d / "memory.db").execute("SELECT id, content, category FROM memories")}
    perfil_antes = (d / "memory_profile.json").read_bytes()
    with _app(tmp_path, monkeypatch)[0] as c:
        assert not c.app.state.memory_store.degraded
    con = sqlite3.connect(d / "memory.db")
    assert con.execute("PRAGMA user_version").fetchone()[0] == 4
    filas = con.execute("SELECT id, content, category, vec, vec_scheme, embedding FROM memories").fetchall()
    assert {r[0]: (r[1], r[2]) for r in filas} == antes and len(filas) == info["n_memorias"]
    assert all(isinstance(r[3], bytes) and len(r[3]) == 8 * 4 and r[4].startswith("nomic") and r[5] == "" for r in filas)   # float32 × dim 8
    con.close()
    assert (d / "memory_profile.json").read_bytes() == perfil_antes               # el perfil no se toca
    assert any((d / "backups").glob("*-v0/memory.db"))                             # copia previa de la memoria 1.1


def test_memoria_1_1_sin_tabla_meta_se_marca_como_legado_sin_prefijo(tmp_path, monkeypatch):
    d = tmp_path / "d"
    fx.crear_memoria_1_1(d, con_meta=False)
    with _app(tmp_path, monkeypatch)[0]:
        pass
    esquemas = {r[0] for r in sqlite3.connect(d / "memory.db").execute("SELECT vec_scheme FROM memories")}
    assert esquemas == {"legacy-noprefix|8"}                                       # se recalculará, no se mezcla con otro espacio vectorial


# ── Idempotencia ─────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_idempotente_tres_arranques_dejan_exactamente_lo_mismo(tmp_path, monkeypatch):
    d, orig, _ = _perfil(tmp_path)
    estados = []
    for _ in range(3):
        with _app(tmp_path, monkeypatch)[0]:
            pass
        estados.append((_volcado(d / "chats.db"), sqlite3.connect(d / "memory.db").execute("SELECT id, vec, vec_scheme FROM memories ORDER BY id").fetchall(),
                        sorted(p.name.split("-", 2)[-1] for p in (d / "backups").glob("*"))))
    assert estados[0][0] == estados[1][0] == estados[2][0]
    assert estados[0][1] == estados[1][1] == estados[2][1]
    assert estados[0][2] == estados[1][2] == estados[2][2]                         # no se acumulan copias en cada arranque
    assert estados[0][0]["uv"] == max(m.version for m in __import__("app.chats.store", fromlist=["x"]).CHAT_MIGRATIONS) and len(estados[0][0]["conversations"]) == len(orig)


# ── Interrupciones ───────────────────────────────────────────────────────────────────────────────────────────────────────
def test_proceso_muerto_de_verdad_a_mitad_de_la_importacion_no_deja_medias_y_se_reintenta(tmp_path, monkeypatch):
    """Un proceso real que muere (os._exit) DENTRO de la transacción de importación: no queda nada a medias y el JSON sigue entero."""
    d, orig, _ = _perfil(tmp_path)
    guion = (
        "import os, sys\nfrom pathlib import Path\nsys.path.insert(0, %r)\nfrom app.chats import store as st\n"
        "from app.migrations.runner import run_migrations\n"
        "real = st.ChatStore._upsert\nn = {'i': 0}\n"
        "def muere(self, c, conv, pos):\n    n['i'] += 1\n    if n['i'] == 3:\n        os._exit(9)\n    return real(self, c, conv, pos)\n"
        "st.ChatStore._upsert = muere\n"
        "d = Path(%r)\nrun_migrations(d / 'chats.db', st.CHAT_MIGRATIONS, backup_root=d / 'backups')\n"
        "st.import_legacy_ui_state(st.ChatStore(d / 'chats.db'), d / 'ui_state.json', d / 'backups')\n" % (str(ROOT / "backend"), str(d)))
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path), "ANDROMEDA_DATA_DIR": str(d),
           "SYSTEMROOT": os.environ.get("SYSTEMROOT", "")}
    r = subprocess.run([sys.executable, "-I", "-c", guion], env=env, capture_output=True, text=True, timeout=120)  # nosec B603
    assert r.returncode == 9, r.stderr[-400:]
    assert sqlite3.connect(d / "chats.db").execute("SELECT COUNT(*) FROM conversations").fetchone()[0] == 0      # la transacción no se confirmó
    assert json.loads((d / "ui_state.json").read_text(encoding="utf-8"))[CONV_KEY] == orig                      # el JSON original sigue entero
    with _app(tmp_path, monkeypatch)[0] as c:
        assert not c.app.state.read_only_reason and c.app.state.chat_store.count() == len(orig)
        assert [x["id"] for x in c.app.state.chat_store.list_conversations()] == [x["id"] for x in orig]


def test_caida_tras_importar_y_antes_de_reescribir_el_json_no_duplica(tmp_path, monkeypatch):
    d, orig, _ = _perfil(tmp_path)
    from app.core import fsutil
    real = fsutil.atomic_write_text

    def falla_ui(path, text, *a, **k):
        if Path(path).name == "ui_state.json":
            raise OSError("caída simulada al reescribir ui_state.json")
        return real(path, text, *a, **k)
    monkeypatch.setattr(fsutil, "atomic_write_text", falla_ui)
    with _app(tmp_path, monkeypatch)[0] as c:
        assert c.app.state.chat_store.count() == len(orig)                         # las conversaciones SÍ están en la base
    monkeypatch.setattr(fsutil, "atomic_write_text", real)
    antes = _volcado(d / "chats.db")
    with _app(tmp_path, monkeypatch)[0] as c:
        assert c.app.state.chat_store.count() == len(orig) and not c.app.state.read_only_reason     # no reimporta ni duplica
    assert _volcado(d / "chats.db") == antes


def test_memoria_con_migracion_que_falla_se_restaura_y_se_reintenta(tmp_path, monkeypatch):
    d, _, _ = _perfil(tmp_path)
    antes = sqlite3.connect(d / "memory.db").execute("SELECT id, content, embedding FROM memories ORDER BY id").fetchall()
    from app.memory import store as ms
    real = ms._m2_hechos_y_log
    monkeypatch.setattr(ms, "_m2_hechos_y_log", lambda conn: (_ for _ in ()).throw(RuntimeError("fallo simulado en la 2")))
    with _app(tmp_path, monkeypatch)[0] as c:
        assert c.app.state.memory_store.degraded and "falló" in c.app.state.memory_store.migration_error
    con = sqlite3.connect(d / "memory.db")
    assert con.execute("PRAGMA user_version").fetchone()[0] == 0                   # la 1 (ya confirmada) se deshizo con la copia previa
    assert con.execute("SELECT id, content, embedding FROM memories ORDER BY id").fetchall() == antes
    con.close()
    monkeypatch.setattr(ms, "_m2_hechos_y_log", real)
    with _app(tmp_path, monkeypatch)[0] as c:
        assert not c.app.state.memory_store.degraded
    assert sqlite3.connect(d / "memory.db").execute("PRAGMA user_version").fetchone()[0] == 4


def test_proceso_muerto_de_verdad_a_mitad_de_la_migracion_de_memoria_se_completa_al_volver(tmp_path):
    """Un proceso real que muere (os._exit) DENTRO de la migración 2: SQLite deshace lo no confirmado; el siguiente arranque termina."""
    d = tmp_path / "d"
    fx.crear_memoria_1_1(d)
    guion = (
        "import os, sys\nsys.path.insert(0, %r)\nfrom app.memory import store as ms\n"
        "real = ms._m2_hechos_y_log\n"
        "def muere(conn):\n    real(conn)\n    os._exit(9)          # tras tocar el esquema, antes de confirmar\n"
        "ms._m2_hechos_y_log = muere\n"
        "ms.SemanticMemoryStore(db_path=%r, ollama_url='http://127.0.0.1:9')\n" % (str(ROOT / "backend"), str(d / "memory.db")))
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path), "ANDROMEDA_DATA_DIR": str(d),
           "SYSTEMROOT": os.environ.get("SYSTEMROOT", "")}
    r = subprocess.run([sys.executable, "-I", "-c", guion], env=env, capture_output=True, text=True, timeout=120)  # nosec B603
    assert r.returncode == 9, r.stderr[-400:]
    con = sqlite3.connect(d / "memory.db")
    assert con.execute("PRAGMA user_version").fetchone()[0] == 1                   # la 1 confirmada, la 2 sin confirmar
    assert con.execute("SELECT COUNT(*) FROM memories").fetchone()[0] == 4
    assert "valid_from" not in [x[1] for x in con.execute("PRAGMA table_info(memories)")]   # nada de la 2 a medias
    con.close()
    from app.memory.store import SemanticMemoryStore
    s = SemanticMemoryStore(db_path=str(d / "memory.db"), ollama_url="http://127.0.0.1:9")
    assert not s.degraded
    s.close()
    con = sqlite3.connect(d / "memory.db")
    assert con.execute("PRAGMA user_version").fetchone()[0] == 4 and con.execute("SELECT COUNT(*) FROM memories").fetchone()[0] == 4


# ── Datos corruptos ──────────────────────────────────────────────────────────────────────────────────────────────────────
_BUENA = {"id": "ok", "title": "buena", "messages": [{"role": "user", "content": "hola ñ"}]}


def _con_ui(tmp_path, monkeypatch, contenido: bytes):
    d = tmp_path / "d"
    d.mkdir(parents=True, exist_ok=True)
    (d / "ui_state.json").write_bytes(contenido)
    return _app(tmp_path, monkeypatch)[0], d


@pytest.mark.parametrize("mala", [
    {"id": "m1", "title": {"x": 1}, "messages": []},                               # título no escalar
    {"id": "m2", "createdAt": {"x": 1}, "messages": []},
    {"id": "m3", "messages": [{"role": ["u"], "content": "x"}]},                   # rol no escalar
    {"id": "m4", "title": 2 ** 70, "messages": []},                                # entero que no cabe en SQLite
    {"id": "m5", "title": "\ud800", "messages": [{"role": "user", "content": "x\udc00"}]},   # sustituto UTF-16 suelto (JSON mal escapado)
], ids=["titulo-dict", "fecha-dict", "rol-lista", "entero-enorme", "sustituto-suelto"])
def test_una_conversacion_corrupta_no_impide_importar_las_demas_y_no_se_pierde(tmp_path, monkeypatch, mala):
    c, d = _con_ui(tmp_path, monkeypatch, json.dumps({CONV_KEY: [mala, _BUENA]}).encode("ascii"))
    with c:
        assert not c.app.state.read_only_reason                                    # antes: toda la app en solo lectura y 0 chats
        assert c.app.state.chat_store.count() == 1 and c.app.state.chat_store.get("ok")["messages"][0]["content"] == "hola ñ"
    ui = json.loads((d / "ui_state.json").read_text(encoding="utf-8"))
    assert ui["andromeda_conversations_no_importadas"] == [mala]                    # la mala NO se tira: queda guardada aparte
    assert any((d / "backups").glob("*ui_state.json"))


@pytest.mark.parametrize("basura", [[None, 5, "x", {"title": "sin id"}, {"id": 7}], {"a": 1}, "texto"], ids=["entradas-raras", "dict", "cadena"])
def test_conversaciones_con_forma_rara_arrancan_y_conservan_el_json(tmp_path, monkeypatch, basura):
    c, d = _con_ui(tmp_path, monkeypatch, json.dumps({CONV_KEY: basura, "andromeda_theme": "dark"}).encode())
    with c:
        assert not c.app.state.read_only_reason
        assert c.get("/api/uistate").status_code == 200
    assert json.loads((d / "ui_state.json").read_text(encoding="utf-8"))["andromeda_theme"] == "dark"


@pytest.mark.parametrize("contenido", [b"[1,2,3]", b'"hola"', b"null", b'{"andromeda_conversations":[{"id":"a","messages":[{"role":"user","content":"hola',
                                       b'{"andromeda_theme":"\xff\xfe"}', b""], ids=["lista", "cadena", "null", "cortado", "utf8-roto", "vacio"])
def test_ui_state_con_contenido_inservible_arranca_y_responde_sin_perder_el_original(tmp_path, monkeypatch, contenido):
    c, d = _con_ui(tmp_path, monkeypatch, contenido)
    with c:
        assert not c.app.state.read_only_reason
        r = c.get("/api/uistate")
        assert r.status_code == 200 and isinstance(r.json()["state"], dict)
        assert c.put("/api/uistate/andromeda_theme", json={"value": "light"}).status_code == 200
    if contenido.strip():
        assert any(d.glob("ui_state.json.corrupt-*")) and next(d.glob("ui_state.json.corrupt-*")).read_bytes() == contenido


def test_memoria_con_vectores_ilegibles_conserva_los_recuerdos(tmp_path, monkeypatch):
    d, _, _ = _perfil(tmp_path)
    con = sqlite3.connect(d / "memory.db")
    con.execute("UPDATE memories SET embedding='no es json {' WHERE id='mem000'")
    con.execute("UPDATE memories SET embedding='' WHERE id='mem001'")
    con.execute("UPDATE memories SET embedding='[1,2' WHERE id='mem002'")
    con.commit()
    con.close()
    with _app(tmp_path, monkeypatch)[0] as c:
        assert not c.app.state.memory_store.degraded
    con = sqlite3.connect(d / "memory.db")
    assert con.execute("SELECT COUNT(*) FROM memories").fetchone()[0] == 4
    assert con.execute("SELECT COUNT(*) FROM memories WHERE vec IS NULL").fetchone()[0] == 3       # se recalcularán; el texto está intacto
    con.close()


def test_memoria_que_no_es_sqlite_se_archiva_no_se_borra(tmp_path, monkeypatch):
    d = tmp_path / "d"
    d.mkdir()
    basura = os.urandom(4096)
    (d / "memory.db").write_bytes(basura)
    with _app(tmp_path, monkeypatch)[0] as c:
        assert c.app.state.memory_store is not None
    archivadas = list(d.glob("memory.corrupt-*.db"))
    assert len(archivadas) == 1 and archivadas[0].read_bytes() == basura


# ── Copia previa y retroceso ─────────────────────────────────────────────────────────────────────────────────────────────
def test_migracion_que_falla_devuelve_la_base_a_su_estado_exacto_y_deja_copia_restaurable(tmp_path, monkeypatch):
    from app.chats.store import CHAT_MIGRATIONS
    from app.migrations.runner import Migration, run_migrations
    d, orig, _ = _perfil(tmp_path)
    with _app(tmp_path, monkeypatch)[0]:
        pass                                                                       # llega a chats.db v1 con los datos de 1.1
    db = d / "chats.db"
    antes = _volcado(db)

    def rota(conn):
        conn.execute("DELETE FROM messages WHERE idx=0")                           # destruye datos y luego falla
        conn.execute("ALTER TABLE tabla_que_no_existe ADD COLUMN x TEXT")
    res = run_migrations(db, CHAT_MIGRATIONS + [Migration(max(m.version for m in CHAT_MIGRATIONS) + 1, "rota", rota)], backup_root=d / "backups-prueba")
    assert not res.ok and res.read_only and res.backup_path and res.backup_path.exists()
    assert _volcado(db) == antes                                                   # exactamente como estaba
    assert _volcado(res.backup_path) == antes                                      # y la copia previa es una copia fiel
    bak = d / "restaurada.db"
    shutil.copy2(res.backup_path, bak)
    assert _volcado(bak) == antes


def test_base_con_esquema_mas_nuevo_no_se_toca(tmp_path, monkeypatch):
    d, orig, _ = _perfil(tmp_path)
    with _app(tmp_path, monkeypatch)[0]:
        pass
    con = sqlite3.connect(d / "chats.db")
    con.execute("PRAGMA user_version=99")
    con.close()
    antes = hashlib.sha256((d / "chats.db").read_bytes()).hexdigest()
    with _app(tmp_path, monkeypatch)[0] as c:
        assert c.app.state.read_only_reason and "más nueva" in c.app.state.read_only_reason
    assert hashlib.sha256((d / "chats.db").read_bytes()).hexdigest() == antes


# ── Validador de perfiles reales ─────────────────────────────────────────────────────────────────────────────────────────
def test_validador_de_perfil_real_da_ok_no_toca_el_origen_y_no_filtra_datos_personales(tmp_path):
    d, orig, _ = _perfil(tmp_path)
    antes = vr.huella_arbol(d)
    inf = vr.validar(d, arranques=2)
    assert inf["veredicto"] == "OK" and inf["origen_intacto"] and vr.huella_arbol(d) == antes and inf["hallazgos"] == []
    assert inf["antes"]["ui_state"]["conversaciones_en_json"] == len(orig) and inf["despues"]["chats_db"]["conversaciones"] == len(orig)
    assert inf["despues"]["chats_db"]["mensajes"] == sum(len(c["messages"]) for c in orig)
    assert inf["despues"]["memory_db"]["user_version"] == 4
    texto = json.dumps(inf, ensure_ascii=False) + vr.a_markdown(inf)
    privados = ["Resume el RGPD", "ñandú", "日本語", "B-tree", "Badalona", "Se llama Ana", "Responde siempre", "notas.txt", str(tmp_path), "Ollama no responde",
                "proyecto-1"] + [c["id"] for c in orig] + [c["title"] for c in orig]
    assert not [p for p in privados if p in texto]


def test_validador_detecta_perdida_de_recuerdos_y_datos_ilegibles(tmp_path):
    d, _, _ = _perfil(tmp_path)
    (d / "memory.db").write_bytes(os.urandom(2048))                                 # recuerdos ilegibles: la app archiva y crea otra vacía
    inf = vr.validar(d, arranques=1)
    assert inf["veredicto"] == "FALLO" and any(h["id"] == "H7" for h in inf["hallazgos"])
    assert inf["origen_intacto"]


def test_validador_no_copia_secretos_ni_copias_antiguas(tmp_path):
    d, _, _ = _perfil(tmp_path)
    (d / "mcp_secrets.json").write_text('{"token":"SECRETO"}')
    (d / "credentials.json").write_text("{}")
    (d / "backups").mkdir()
    (d / "backups" / "viejo.json").write_text("{}")
    destino = tmp_path / "copia"
    destino.mkdir()
    vr.copiar_sin_secretos(d, destino)
    nombres = {p.name for p in destino.rglob("*")}
    assert "mcp_secrets.json" not in nombres and "credentials.json" not in nombres and "viejo.json" not in nombres and "ui_state.json" in nombres


def test_validador_sale_con_2_si_la_carpeta_no_existe(tmp_path):
    assert vr.main([str(tmp_path / "no-existe"), "--informe", str(tmp_path / "i")]) == 2
