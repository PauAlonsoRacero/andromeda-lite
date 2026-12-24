"""N3-027 (maestro ver4.2): reemplazar una clave no pierde el vector anterior si el nuevo es inválido o la inserción falla;
validación (dimensión, finitud, k) uniforme en los back-ends; la reserva de sqlite-vec es visible."""
import logging
import sqlite3
import sys
import types

import pytest

from app.memory.vector_index import BruteForceIndex, SqliteVecIndex, _np, make_index


def _brutes():
    out = [lambda d: BruteForceIndex(d, use_numpy=False)]
    if _np is not None:
        out.append(lambda d: BruteForceIndex(d, use_numpy=True))
    return out


@pytest.fixture(params=_brutes(), ids=lambda f: "x")
def mk(request):
    return request.param


@pytest.mark.parametrize("malo", [[float("nan"), 0], [float("inf"), 0], [1, 2, 3], ["a", "b"], [None, 1]])
def test_reemplazo_invalido_conserva_el_anterior(mk, malo):
    ix = mk(2)
    ix.add("a", [1, 0])
    with pytest.raises((ValueError, TypeError)):
        ix.add("a", malo)
    assert len(ix) == 1
    r = ix.search([1, 0], 1)
    assert r and r[0][0] == "a" and r[0][1] > 0.99


def test_busqueda_validada_igual_con_indice_vacio_o_lleno(mk):
    vacio, lleno = mk(2), mk(2)
    lleno.add("a", [1, 0])
    for ix in (vacio, lleno):
        with pytest.raises(ValueError):
            ix.search([1, 0, 0])
        with pytest.raises(ValueError):
            ix.search([float("nan"), 0])


@pytest.mark.parametrize("k", [0, -1, -5])
def test_k_no_positivo_devuelve_vacio(mk, k):
    ix = mk(2)
    ix.add("a", [1, 0])
    ix.add("b", [0, 1])
    assert ix.search([1, 0], k=k) == []


def test_reemplazo_valido_sigue_funcionando(mk):
    ix = mk(2)
    ix.add("a", [1, 0])
    ix.add("a", [0, 1])
    assert len(ix) == 1 and ix.search([0, 1], 1)[0][1] > 0.99


# ── SqliteVecIndex: transacción única (sin sqlite-vec real: tablas planas + stub del módulo) ─────────────────────
@pytest.fixture
def vec_falso(monkeypatch):
    stub = types.SimpleNamespace(serialize_float32=lambda v: b"".join(int(round(x * 1000)).to_bytes(4, "little", signed=True) for x in v),
                                 load=lambda c: None)
    monkeypatch.setitem(sys.modules, "sqlite_vec", stub)
    ix = SqliteVecIndex.__new__(SqliteVecIndex)
    ix.dim = 2
    ix._c = sqlite3.connect(":memory:")
    ix._c.execute("CREATE TABLE v(rowid INTEGER PRIMARY KEY, emb BLOB)")
    ix._c.execute("CREATE TABLE k(rowid INTEGER PRIMARY KEY, key TEXT UNIQUE)")
    return ix


def test_sqlitevec_segundo_insert_fallido_conserva_el_anterior(vec_falso):
    ix = vec_falso
    ix.add("a", [1, 0])
    antes = ix._c.execute("SELECT k.key, v.emb FROM k JOIN v ON v.rowid=k.rowid").fetchall()
    # el INSERT en v del reemplazo falla (trigger) DESPUÉS de haber borrado/insertado en k
    ix._c.execute("CREATE TRIGGER falla BEFORE INSERT ON v BEGIN SELECT RAISE(ABORT, 'boom'); END")
    with pytest.raises(sqlite3.DatabaseError):
        ix.add("a", [0, 1])
    despues = ix._c.execute("SELECT k.key, v.emb FROM k JOIN v ON v.rowid=k.rowid").fetchall()
    assert despues == antes and len(ix) == 1


def test_sqlitevec_valida_antes_de_tocar_nada(vec_falso):
    ix = vec_falso
    ix.add("a", [1, 0])
    antes = ix._c.execute("SELECT key FROM k").fetchall()
    for malo in ([float("nan"), 0], [1, 2, 3]):
        with pytest.raises(ValueError):
            ix.add("a", malo)
    assert ix._c.execute("SELECT key FROM k").fetchall() == antes
    assert ix._c.execute("SELECT COUNT(*) FROM v").fetchone()[0] == 1


def test_sqlitevec_reemplazo_ok_deja_una_fila(vec_falso):
    ix = vec_falso
    ix.add("a", [1, 0])
    ix.add("a", [0, 1])
    assert len(ix) == 1 and ix._c.execute("SELECT COUNT(*) FROM v").fetchone()[0] == 1


def test_fallback_a_fuerza_bruta_es_visible(caplog):
    with caplog.at_level(logging.WARNING, logger="app.memory.vector_index"):
        ix = make_index(3, "sqlite-vec")
    if ix.name == "bruteforce":                         # sqlite-vec no instalado (caso de este entorno)
        assert ix.fallback_reason and any("sqlite-vec" in m for m in caplog.messages)
    else:
        assert ix.name == "sqlite-vec"
    assert make_index(3).fallback_reason is None
