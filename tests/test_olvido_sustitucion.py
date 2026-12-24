"""Olvido con sustitución (DECISIONES-maestro-ver4.2, 30-nov): «olvida que vivía en Lyon» ya no se lleva el dato VIGENTE.

Un recuerdo mixto («Ya no vivo en Lyon, ahora vivo en Bolonia») se reescribe con solo lo vigente («Vivo en Bolonia»), sin
vector (pendiente de reindexar) y sin derivados; el recuerdo solo antiguo se borra; el que no tiene relación queda intacto.
Banco simulado determinista (sin modelos), mismo fixture que tests/test_aud_memoria_contexto.py.
"""
from __future__ import annotations

import asyncio
import time

import pytest

T0 = 1_760_000_000


def _run(c):
    return asyncio.run(c)


def _iso(d):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(T0 + d * 86400))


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


def _todos(s):
    return [r["content"] for r in _run(s.list_all(limit=100_000, include_superseded=True))]


def _prompt(s, q, prof=None):
    from app.core import prompt_builder as pb
    parts = pb.PromptParts(message=q)
    _run(pb.add_memory_async(parts, q, prof, s, incognito=False))
    parts.meta["num_ctx"] = 8192
    return parts.render()


CASOS = [
    # (orden, solo antiguo, mixto, vigente esperado, sin relación)
    ("olvida que vivía en Lyon", "Vivo en Lyon", "Ya no vivo en Lyon, ahora vivo en Bolonia", "Vivo en Bolonia",
     "Me gusta el ajedrez"),
    ("oblida que visc a Lió", "Visc a Lió", "Ja no visc a Lió, ara visc a Bolonya", "Visc a Bolonya", "M'agraden els escacs"),
    ("forget that I lived in Lyon", "I live in Lyon", "I no longer live in Lyon, now I live in Bologna", "I live in Bologna",
     "I like chess"),
]


# ── la pieza pura ─────────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("orden,antiguo,mixto,vigente,otro", CASOS)
def test_vigente_tras_olvido_separa_solo_lo_seguro(orden, antiguo, mixto, vigente, otro):
    from app.memory.ranking import forget_terms, mentions, vigente_tras_olvido
    claves = forget_terms(orden)
    assert mentions(claves, mixto) and mentions(claves, antiguo) and not mentions(claves, otro)
    assert vigente_tras_olvido(claves, mixto) == vigente
    assert vigente_tras_olvido(claves, antiguo) is None              # solo antiguo: se borra entero


@pytest.mark.parametrize("frase", [
    "Ya no vivo en Lyon",                                   # sin parte vigente
    "Vivo en Bolonia y trabajo en Lyon",                    # sin señal de sustitución
    "Ya no vivo en Bolonia, ahora vivo en Lyon",            # lo «vigente» es justo lo olvidado
    "Ahora vivo en Bolonia, pero ya no vivo en Lyon, aunque trabajo en París",   # lo que queda no es contiguo
])
def test_si_no_se_puede_separar_con_seguridad_se_borra(frase):
    from app.memory.ranking import vigente_tras_olvido
    assert vigente_tras_olvido("vivía en Lyon", frase) is None


def test_olvidar_lo_vigente_borra_el_recuerdo_mixto():
    from app.memory.ranking import vigente_tras_olvido
    assert vigente_tras_olvido("vivo en Bolonia", "Ya no vivo en Lyon, ahora vivo en Bolonia") is None


# ── camino de producción: chat («olvida que…») ────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("orden,antiguo,mixto,vigente,otro", CASOS)
def test_chat_reescribe_lo_mixto_borra_lo_antiguo_y_no_toca_lo_demas(store, tmp_path, orden, antiguo, mixto, vigente, otro):
    from app.core import prompt_builder as pb
    from app.memory.profile import MemoryProfile
    prof = MemoryProfile(tmp_path / "p.json")
    prof.upsert_fact("ubicacion", mixto)
    prof.upsert_fact("gustos", otro)
    _run(store.add_fact(antiguo, created_at=_iso(1), decide=False))
    mid = _run(store.add_fact(mixto, created_at=_iso(10), decide=False))
    _run(store.add_fact(otro, created_at=_iso(2), decide=False))
    parts = pb.PromptParts()
    assert _run(pb.handle_memory_commands(parts, orden, prof, store, False)) == "forgot"
    quedan = _todos(store)
    assert antiguo not in quedan and mixto not in quedan
    assert vigente in quedan and otro in quedan
    assert not any(("Lyon" in t or "Lió" in t) for t in quedan)
    assert prof.get()["facts"] == {"ubicacion": vigente, "gustos": otro}
    with store._lock:
        fila = store._db().execute("SELECT content, vec, vec_scheme FROM memories WHERE id=?", (mid,)).fetchone()
    assert fila["content"] == vigente and fila["vec"] is None and fila["vec_scheme"] is None   # pendiente de reindexar
    aviso = parts.render()
    assert vigente in aviso                                           # el modelo sabe qué se conserva


def test_donde_vivo_sigue_respondiendo_bolonia_por_produccion(store, tmp_path):
    from app.core import prompt_builder as pb
    from app.memory.profile import MemoryProfile
    prof = MemoryProfile(tmp_path / "p.json")
    _run(store.add_fact("Vivo en Lyon", created_at=_iso(1)))
    _run(store.add_fact("Ya no vivo en Lyon, ahora vivo en Bolonia", created_at=_iso(10)))   # sustituye (AUD-MEM-01)
    prof.upsert_fact("ubicacion", "Ya no vivo en Lyon, ahora vivo en Bolonia")
    _run(pb.handle_memory_commands(pb.PromptParts(), "olvida que vivía en Lyon", prof, store, False))
    p = _prompt(store, "¿Dónde vivo?", prof=prof)
    assert "Bolonia" in p and "Lyon" not in p
    p2 = _prompt(store, "¿Dónde vivo?")                               # solo el almacén (sin perfil)
    assert "Bolonia" in p2 and "Lyon" not in p2


# ── herramienta del agente (forget) y deshacer ────────────────────────────────────────────────────────────────────────
def test_herramienta_forget_usa_el_mismo_criterio(store):
    from app.agent.memory_tools import _forget_in_store
    _run(store.add_fact("Ya no vivo en Lyon, ahora vivo en Bolonia", decide=False))
    _run(store.add_fact("Vivo en Lyon", decide=False))
    assert _run(_forget_in_store(store, "vivía en Lyon", [])) == 2
    assert _todos(store) == ["Vivo en Bolonia"]


def test_reescritura_invalida_derivados_y_se_puede_deshacer(store):
    mid = _run(store.add_fact("Ya no vivo en Lyon, ahora vivo en Bolonia", decide=False))
    der = _run(store.add_fact("Resumen: se mudó de Lyon a Bolonia", decide=False, root_id=mid, evidence_kind="derived"))
    r = _run(store.forget_matching("vivía en Lyon"))
    assert r == {"borrados": 0, "reescritos": 1}                       # el resumen derivado cae con la reescritura
    assert _todos(store) == ["Vivo en Bolonia"] and der
    assert store.is_tombstoned_text("Ya no vivo en Lyon, ahora vivo en Bolonia")   # una copia restaurada no lo resucita
    log = [e for e in store.history(50) if e.get("op") == "rewrite"]
    assert log and store.undo(log[0]["id"])
    assert "Ya no vivo en Lyon, ahora vivo en Bolonia" in _todos(store)
    assert not store.is_tombstoned_text("Ya no vivo en Lyon, ahora vivo en Bolonia")
