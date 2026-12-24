"""PMN-003: vista canónica de notas por tema (fuentes, fechas, vigencia, confianza, historia) y revisión sin hechos nuevos.
Sin modelo real: la «propuesta del modelo» es un dato escrito a mano."""
import asyncio

import pytest

from app.memory import blocks as mb
from app.memory import review as rv


def _run(c):
    return asyncio.new_event_loop().run_until_complete(c)


@pytest.fixture()
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DIAGNOSTICS", "0")
    from app.memory.store import SemanticMemoryStore
    s = SemanticMemoryStore(db_path=str(tmp_path / "m.db"), ollama_url="http://127.0.0.1:1")

    async def sin_vectores(texts, kind="document"):
        return [None] * len(texts)
    s.embed.embed_batch = sin_vectores
    yield s
    s.close()


def _add(s, text, **kw):
    return _run(s.add_fact(text, decide=False, **kw))


def test_nota_lleva_fuente_fecha_vigencia_y_confianza(store):
    i = _add(store, "Trabajo en Aritex como técnico de sistemas", category="work", event_date="2026-05-01",
             source_ref="chat:c1", confidence=0.9)
    v = mb.topic_notes(store)
    assert "work" in v["topics"]
    n = v["topics"]["work"][0]
    assert n["id"] == i and n["source_ids"] and n["captured"] and n["event_date"] == "2026-05-01"
    assert n["vigencia"]["state"] == "vigente" and n["confidence"] == 0.9 and n["belief"] == "declared"
    assert v["index"] == [{"topic": "work", "count": 1, "ids": [i]}]       # índice breve, sin texto


def test_historia_solo_si_se_pide_y_no_se_borra_la_contradiccion(store):
    viejo = _add(store, "Vivo en Badalona", category="place")
    with store._lock:
        c = store._db()
        nuevo = mb._insert_unified(c, store, mb.list_blocks(store)[0], "Vivo en Barcelona", "reference", "cambio", "user")
        c.commit()
    sin = mb.topic_notes(store)["topics"]["place"][0]
    assert sin["id"] == nuevo and sin["history"] == []
    con = mb.topic_detail(store, "place", query="¿dónde vivía antes?")
    assert con["history"] is True
    h = con["notes"][0]["history"]
    assert [x["id"] for x in h] == [viejo] and h[0]["text"] == "Vivo en Badalona" and h[0]["valid_until"]
    assert mb.wants_history("what did I say before?") and not mb.wants_history("dónde vivo")


def test_tema_largo_no_se_inyecta_entero(store):
    for k in range(30):
        _add(store, f"Nota número {k} sobre el tema largo", category="topic")
    d = mb.topic_detail(store, "topic")
    assert d["total"] == 30 and len(d["notes"]) == mb.NOTES_DETAIL_MAX and d["truncated"]
    assert len(mb.topic_notes(store)["index"][0]["ids"]) == mb.NOTES_DETAIL_MAX


def test_rechazada_y_otro_ambito_no_aparecen(store):
    a = _add(store, "Dato secreto del proyecto", category="p", scope="project:abc")
    b = _add(store, "Dato global visible", category="g")
    assert "p" not in mb.topic_notes(store, "global")["topics"]
    assert "p" in mb.topic_notes(store, "project:abc")["topics"]
    store.reject(b)
    assert "g" not in mb.topic_notes(store, "global")["topics"]
    assert a


def test_unsupported_new_facts(store):
    _add(store, "Mi gato se llama Miso", category="pets")
    assert mb.unsupported_new_facts(store, "Mi gato se llama Miso", "El gato se llama Miso") == []
    sin = mb.unsupported_new_facts(store, "Mi gato se llama Miso", "Mi gato Miso tiene 7 años y vive en Lyon")
    assert "7" in sin and "Lyon" in sin


def test_consolidacion_descarta_hecho_sin_soporte_y_propone_el_sustentado(store, monkeypatch):
    a = _add(store, "Trabajo en una empresa de Badalona", category="work")
    from app.memory import extractor_v2 as x2

    async def falso(model, u, a_, vivos, mode=""):          # doble: NO es un modelo real
        return [{"op": "update", "ref_id": a, "texto": "Trabajo en Google desde 2019", "tipo": "reference", "motivo": "m"}]
    monkeypatch.setattr(x2, "run", falso)
    r = _run(mb.consolidate(store, model=object(), propose=True))
    assert r["propuestas"] == 0 and r["sin_soporte"] == 1

    async def bueno(model, u, a_, vivos, mode=""):
        return [{"op": "update", "ref_id": a, "texto": "Trabajo en una empresa en Badalona", "tipo": "reference", "motivo": "m"}]
    monkeypatch.setattr(x2, "run", bueno)
    r = _run(mb.consolidate(store, model=object(), propose=True))
    assert r["propuestas"] == 1 and "sin_soporte" not in r
    assert [b.value for b in mb.list_blocks(store)] == ["Trabajo en una empresa de Badalona"]   # nada aplicado
