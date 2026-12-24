"""MEM-LEX y MEM-MQ (30-nov): vocabulario distinto es/ca/en y preguntas con dos hechos. Bancos simulados deterministas, sin modelos.

MEM-LEX · «Quin ordinador tinc?» no encontraba «Tinc un portàtil…» (mul-05 del banco de memoria) → conceptos por palabra entera.
MEM-MQ  · en una pregunta con dos temas el vector queda a medio camino (coseno ≈ 0,707 con cada recuerdo, por debajo de
          SEMANTIC_ONLY_MIN) y el recuerdo sin palabras en común se perdía → una búsqueda por parte + fusión por cobertura.
"""
from __future__ import annotations

import asyncio
import math
import time

import pytest

T0 = 1_760_000_000


def _run(c):
    return asyncio.run(c)


def _iso(d):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(T0 - d * 86400))


def _store(tmp_path, embed=None):
    from app.memory.store import SemanticMemoryStore
    s = SemanticMemoryStore(db_path=str(tmp_path / "m.db"), ollama_url="http://127.0.0.1:1")

    async def sin_vectores(texts, kind="document"):
        return [None] * len(texts)
    s.embed.embed_batch = embed or sin_vectores
    return s


def _buscar(s, recuerdos, q, k=3):
    ids = {}
    for i, t in enumerate(recuerdos):
        ids[_run(s.add_fact(t, created_at=_iso(10 + i * 7), source="test"))] = t
    return [ids[r["id"]] for r in _run(s.search(q, k=k, now=T0))]


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DIAGNOSTICS", "0")
    monkeypatch.delenv("ANDROMEDA_MEM_MULTIQUERY", raising=False)
    monkeypatch.delenv("ANDROMEDA_MEM_LEXICON", raising=False)


# ── MEM-LEX ───────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_conceptos_por_palabra_entera_no_por_raiz():
    from app.memory import lexicon as lx
    assert lx.tags_of("Quin ordinador tinc?") & lx.tags_of("Tinc un portàtil amb 16 GB")
    assert lx.tags_of("What laptop do I have?") & lx.tags_of("Tengo un ordenador")
    assert lx.tags_of("Soc al·lèrgic als fruits secs") & lx.tags_of("¿Tengo alguna alergia?")
    for sin in ("¿Cómo ordeno mis fotos?", "Quiero ordenar el cuarto", "On és la cotxera?", "Quin sou cobres?",
                "Aquest home és alt", "el papa Francisco", "paga la cuenta", "cumple lo prometido"):
        assert lx.tags_of(sin) == frozenset(), sin
    assert lx.tagged("hola") == "hola"


def test_mul05_ordinador_portatil_llegan_los_dos(tmp_path):
    s = _store(tmp_path)
    try:
        got = _buscar(s, ["Tinc un portàtil amb 16 GB de RAM", "Faig servir Linux amb Ubuntu", "M'agrada el cafè"],
                      "Quin ordinador tinc i quin sistema faig servir?")
        assert "Tinc un portàtil amb 16 GB de RAM" in got and "Faig servir Linux amb Ubuntu" in got
    finally:
        s.close()


def test_lexico_apagado_por_variable_vuelve_al_comportamiento_anterior(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_MEM_LEXICON", "0")
    s = _store(tmp_path)
    try:
        assert _buscar(s, ["Tengo un coche eléctrico"], "Quin cotxe tinc?") == []
    finally:
        s.close()


@pytest.mark.parametrize("q,recuerdo", [
    ("¿Cómo ordeno mis fotos?", "Tengo un portátil con 16 GB"),
    ("On és la cotxera?", "Tinc un cotxe vermell"),
    ("Do I have a cat?", "Tinc un gos"),
    ("¿Qué opinas del papa Francisco?", "Mi padre se llama Jordi"),
    ("¿Qué teléfono tiene la farmacia?", "Mi portátil es un MacBook"),
])
def test_abstencion_no_inventa_coincidencias(tmp_path, q, recuerdo):
    s = _store(tmp_path)
    try:
        assert _buscar(s, [recuerdo], q) == []
    finally:
        s.close()


def test_cruce_de_idiomas_y_recuerdo_trampa(tmp_path):
    s = _store(tmp_path)
    try:
        got = _buscar(s, ["My dog is called Toby", "Mi gato se llama Pixel"], "¿Cómo se llama mi perro?")
        assert got and got[0] == "My dog is called Toby" and "Mi gato se llama Pixel" not in got
    finally:
        s.close()


# ── MEM-MQ ────────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_partes_es_ca_en_y_casos_que_no_se_parten():
    from app.memory.multi_query import partes
    assert partes("¿Qué estudio y dónde hago las prácticas?") == ["Qué estudio", "dónde hago las prácticas"]
    assert partes("Quin ordinador tinc i quin sistema faig servir?") == ["Quin ordinador tinc", "quin sistema faig servir"]
    assert len(partes("What car do I drive and what is my dog's name?")) == 2
    assert partes("What do I study?") == []                          # el «I» inglés no es la «i» catalana
    assert partes("¿Dónde vivo?") == []
    assert partes("¿Cómo me llamo y qué?") == []                      # una parte sin contenido: no se parte
    assert len(partes("¿Gato, perro y hermana; coche y moto?")) <= 3


def test_fusion_por_cobertura_sin_duplicados():
    from app.memory.multi_query import fusionar
    r = lambda i: {"id": i}                                                     # noqa: E731
    out = fusionar([r("a"), r("x"), r("y")], [[r("a"), r("x")], [r("b")]], 3)
    assert [o["id"] for o in out] == ["a", "b", "x"]
    assert [o["id"] for o in fusionar([], [[r("b")], [r("c")]], 3)] == ["b", "c"]
    assert fusionar([], [[], []], 3) == []


def _embed_conceptos():
    """Embedding simulado con dos temas ortogonales: formación (ASIR) y prácticas. Una pregunta con los dos queda a 1/√2."""
    from app.memory import embeddings as emb

    async def f(texts, kind="document"):
        out = []
        for t in texts:
            tl = t.lower()
            v = [1.0 if ("formaci" in tl or "asir" in tl) else 0.0, 1.0 if "práctica" in tl else 0.0, 0.0]
            if not any(v):
                v[2] = 1.0
            out.append(emb.normalize(v))
        return out
    return f


def test_dilucion_sin_partes_pierde_un_recuerdo_y_con_partes_llegan_los_dos(tmp_path, monkeypatch):
    from app.memory import store as st
    assert 1 / math.sqrt(2) < st.SEMANTIC_ONLY_MIN                    # el mecanismo: 0,707 no pasa la puerta solo-semántica
    recuerdos = ["Estudio ASIR en el instituto", "Hago las prácticas en Aritex", "Me gusta el ajedrez"]
    q = "¿Qué formación tengo y dónde hago las prácticas?"
    monkeypatch.setenv("ANDROMEDA_MEM_MULTIQUERY", "0")
    (tmp_path / "a").mkdir()
    s = _store(tmp_path / "a", _embed_conceptos())
    try:
        antes = _buscar(s, recuerdos, q)
    finally:
        s.close()
    assert "Estudio ASIR en el instituto" not in antes                # sin partes: solo llega el que comparte palabras
    monkeypatch.setenv("ANDROMEDA_MEM_MULTIQUERY", "1")
    (tmp_path / "b").mkdir()
    s = _store(tmp_path / "b", _embed_conceptos())
    try:
        despues = _buscar(s, recuerdos, q)
    finally:
        s.close()
    assert "Estudio ASIR en el instituto" in despues and "Hago las prácticas en Aritex" in despues
    assert "Me gusta el ajedrez" not in despues                       # la abstención no empeora


def test_las_partes_no_inflan_el_contador_de_usos(tmp_path):
    s = _store(tmp_path)
    try:
        mid = _run(s.add_fact("Hago las prácticas en Aritex", created_at=_iso(5), source="test"))
        _run(s.search("¿Dónde hago las prácticas y en qué empresa de Aritex?", k=3, now=T0))
        assert s.support(mid)["uses"] == 1
    finally:
        s.close()
