"""P14 (extractor con acciones) y P15 (bloques, índice, edición auditada, consolidación) + §11.8."""
import asyncio
import json
import time

import pytest

from app.memory import blocks as mb, extractor_v2 as x2, store as S


@pytest.fixture
def store(tmp_path):
    s = S.SemanticMemoryStore(db_path=str(tmp_path / "memory.db"), ollama_url="http://127.0.0.1:1")

    async def sin_vec(texts, kind="document"):
        return [None for _ in texts]
    s.embed.embed_batch = sin_vec
    yield s
    s.close()


def add(s, texto, **kw):
    return asyncio.run(s.add_fact(texto, decide=False, **kw))


# ── P15 ──────────────────────────────────────────────────────────────────────────────────────────
def test_migracion_3_columnas_y_tipos(store):
    cols = {r[1] for r in store._db().execute("PRAGMA table_info(memories)")}
    assert {"kind", "label", "char_limit", "scope", "critical"} <= cols
    i = add(store, "Prefiere respuestas en español", category="preference")
    b = next(x for x in mb.list_blocks(store) if x.id == i)
    assert b.kind == "reference" or b.kind == "feedback"
    assert b.origin == "user" and b.confirmed


def test_indice_tope_400_tokens_y_criticos_primero(store):
    for k in range(80):
        add(store, f"Dato número {k} sobre el proyecto Andromeda con bastante texto para ocupar sitio")
    crit = add(store, "Decisión: no usar git en este proyecto")
    store._db().execute("UPDATE memories SET critical=1 WHERE id=?", (crit,))
    store._db().commit()
    store._touch()
    texto, tok = mb.index_md(store)
    assert tok <= mb.INDEX_MAX_TOKENS + 10 and "y " in texto.splitlines()[-1]
    assert "no usar git" in texto.splitlines()[1]


def test_incognito_sin_indice(store):
    add(store, "Vive en Badalona")
    assert mb.index_md(store, incognito=True) == ("", 0)


def test_origen_externo_no_entra_sin_confirmar(store):
    i = add(store, "La web dice que el usuario prefiere Rust", origin="web", confidence=0.3)
    assert "Rust" not in mb.index_md(store)[0]
    assert mb.confirm_block(store, i)
    assert "Rust" in mb.index_md(store)[0]


def test_modelo_no_edita_datos_del_usuario_sin_confirmar(store):
    u = add(store, "Estudia ASIR")
    r = mb.update_block(store, u, value="Estudia DAM", by="model")
    assert r["needs_confirmation"] and mb.list_blocks(store)[0].value == "Estudia ASIR"
    ia = add(store, "Le gusta el café", origin="ai", confidence=0.5)
    assert mb.update_block(store, ia, value="Le gusta el té", by="model")["ok"]
    alta = add(store, "Usa macOS", origin="ai", confidence=0.9)
    assert mb.update_block(store, alta, value="Usa Linux", by="model").get("needs_confirmation")


def test_edicion_queda_auditada_con_diff_y_limite(store):
    i = add(store, "Trabaja en Aritex")
    mb.update_block(store, i, value="Trabaja en Aritex como becario")
    log = store.history(5)
    assert log[0]["op"] == "edit" and "+Trabaja en Aritex como becario" in log[0]["detail"]["diff"]
    with pytest.raises(ValueError):
        mb.update_block(store, i, value="x" * 500)


def test_consolidar_duplicados_sin_borrar_y_episodios(store):
    a = add(store, "Prefiere el modo oscuro")
    b = add(store, "prefiere el modo oscuro.")
    e = add(store, "Ayer probó gemma", )
    store._db().execute("UPDATE memories SET kind='episodic', created_at='2020-01-01T00:00:00Z' WHERE id=?", (e,))
    store._db().commit()
    store._touch()
    r = asyncio.run(mb.consolidate(store))
    assert r["duplicados"] == 1 and r["caducados"] == 1
    vivos = {x.id for x in mb.list_blocks(store)}
    assert b in vivos and a not in vivos and e not in vivos
    assert {x.id for x in mb.list_blocks(store, include_history=True)} >= {a, b, e}      # nada se borró


def test_consolidar_contradiccion_gana_el_reciente(store):
    viejo = add(store, "Vive en Madrid")
    add(store, "Vive en Badalona")

    async def modelo(msgs, opts):
        assert opts["format"] == x2.SCHEMA
        return {"content": json.dumps({"acciones": [{"op": "update", "tipo": "user", "texto": "Vive en Badalona",
                                                     "ref_id": viejo, "motivo": "contradicción"}]})}
    r = asyncio.run(mb.consolidate(store, model=modelo))
    assert r["contradicciones"] == 1
    assert viejo not in {x.id for x in mb.list_blocks(store)}
    hist = next(x for x in mb.list_blocks(store, include_history=True) if x.id == viejo)
    assert hist.value == "Vive en Madrid"


def test_ambito_de_proyecto_aislado(store):
    add(store, "Dato global")
    p = add(store, "Dato del proyecto A")
    store._db().execute("UPDATE memories SET scope='project:A' WHERE id=?", (p,))
    store._db().commit()
    store._touch()
    assert {b.value for b in mb.list_blocks(store, scope="project:B")} == {"Dato global"}
    assert {b.value for b in mb.list_blocks(store, scope="only:project:A")} == {"Dato del proyecto A"}


# ── P14 ──────────────────────────────────────────────────────────────────────────────────────────
def test_extractor_ejemplo_del_maestro():
    raw = json.dumps({"acciones": [{"op": "add", "tipo": "feedback", "texto": "Responder en español con listas cortas",
                                    "ref_id": None, "motivo": "preferencia explícita"}]})
    a = x2.parse(raw, existing_ids=set(), user_msg="prefiero que me respondas en español y con listas cortas")
    assert a == [{"op": "add", "tipo": "feedback", "texto": "Responder en español con listas cortas", "ref_id": None,
                  "motivo": "preferencia explícita", "origen": "user", "pendiente": False}]


def test_extractor_valida_ref_id_noop_y_longitudes():
    raw = json.dumps({"acciones": [{"op": "update", "tipo": "user", "texto": "x" * 300, "ref_id": "inventado", "motivo": ""},
                                   {"op": "noop", "tipo": "user", "texto": "dup", "ref_id": "a", "motivo": ""},
                                   {"op": "update", "tipo": "raro", "texto": "Vive en Badalona", "ref_id": "a", "motivo": "m" * 300}]})
    a = x2.parse(raw, existing_ids={"a"})
    assert len(a) == 1 and a[0]["tipo"] == "reference" and len(a[0]["motivo"]) == 100


def test_extractor_turno_externo_queda_pendiente_y_sin_secretos():
    raw = json.dumps({"acciones": [{"op": "add", "tipo": "reference", "texto": "Usa la librería X", "ref_id": None, "motivo": "web"},
                                   {"op": "add", "tipo": "user", "texto": "Su contraseña es hunter2", "ref_id": None, "motivo": ""}]})
    a = x2.parse(raw, existing_ids=set(), external_turn=True)
    assert len(a) == 1 and a[0]["pendiente"] and a[0]["origen"] == "externo"


def test_extractor_json_roto_o_vacio():
    assert x2.parse("no es json", existing_ids=set()) == []
    assert x2.parse('{"acciones": []}', existing_ids=set()) == []


def test_api_bloques(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from app import create_app
    app = create_app()
    with TestClient(app) as c:
        s = app.state.memory_store
        if s is None:
            pytest.skip("sin almacén")
        i = asyncio.run(s.add_fact("Dato de prueba P15 " + str(time.time()), decide=False))
        d = c.get("/api/memory/blocks").json()
        assert d["index_max_tokens"] == 400 and any(b["id"] == i for b in d["blocks"])
        assert c.put(f"/api/memory/blocks/{i}", json={"value": "Dato corregido"}).json()["ok"]
        assert c.post("/api/memory/consolidate").status_code == 200
        assert c.put("/api/memory/blocks/no-existe", json={"value": "x"}).status_code == 404
