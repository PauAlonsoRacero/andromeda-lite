"""N42-006 — rewind de una conversación solo incluye la compensación (undo/rewind) DESCENDIENTE de la propia, no la de otras."""
import pytest

from app.core.version_store import VersionStore


@pytest.fixture
def st(tmp_path):
    root = tmp_path / "ws"; root.mkdir()
    return VersionStore(root, tmp_path / "store")


def _paths(plan):
    return sorted(f["path"] for f in plan["files"]) + ["!" + c for c in plan["conflicts"]]


def test_rewind_de_A_no_toca_el_archivo_exclusivo_de_B_aunque_B_deshiciera(st):
    cpA = st.begin("A", "t1")
    st.write(cpA, "a.txt", b"A1")
    cpB = st.begin("B", "t1")
    st.write(cpB, "b.txt", b"B1")
    undoB = st.restore(cpB)["undo_cp"]
    assert undoB is not None
    plan = st.rewind_plan(cpA)
    assert _paths(plan) == ["a.txt"]
    st.rewind(cpA)
    assert not (st.root / "a.txt").exists()


def test_rewind_de_A_con_su_propio_undo_funciona(st):
    cpA = st.begin("A", "t1")
    st.write(cpA, "a.txt", b"A1")
    cpA2 = st.begin("A", "t2")
    st.write(cpA2, "a.txt", b"A2")
    st.restore(cpA2)                                        # undoA: vuelve a A1
    assert (st.root / "a.txt").read_bytes() == b"A1"
    plan = st.rewind_plan(cpA)
    assert plan["conflicts"] == [] and _paths(plan) == ["a.txt"]
    st.rewind(cpA)
    assert not (st.root / "a.txt").exists()


def test_archivo_compartido_es_conflicto_explicito(st):
    cpA = st.begin("A", "t1"); st.write(cpA, "s.txt", b"A")
    cpB = st.begin("B", "t1"); st.write(cpB, "s.txt", b"B")
    plan = st.rewind_plan(cpA)
    assert plan["conflicts"] == ["s.txt"]
    res = st.rewind(cpA)
    assert (st.root / "s.txt").read_bytes() == b"B"         # sin force no se pisa lo de B
    assert res.get("conflicts") == ["s.txt"] or res.get("restored") in ([], None)


def test_undo_de_undo_hereda_el_origen(st):
    cpA = st.begin("A", "t1"); st.write(cpA, "a.txt", b"A1")
    cpB = st.begin("B", "t1"); st.write(cpB, "b.txt", b"B1")
    u1 = st.restore(cpB)["undo_cp"]
    u2 = st.restore(u1)["undo_cp"]                          # rehacer B
    assert u2 is not None
    assert _paths(st.rewind_plan(cpA)) == ["a.txt"]
    origins = {r[0]: r[1] for r in st.db.execute("SELECT id, origin FROM checkpoints")}
    assert origins[u1] == "B" and origins[u2] == "B"


def test_checkpoints_antiguos_sin_origen_se_resuelven_por_su_turno_o_se_excluyen(st):
    cpA = st.begin("A", "t1"); st.write(cpA, "a.txt", b"A1")
    cpB = st.begin("B", "t1"); st.write(cpB, "b.txt", b"B1")
    undoB = st.restore(cpB)["undo_cp"]
    st.db.execute("UPDATE checkpoints SET origin=NULL")     # como en un almacén anterior a la migración
    assert _paths(st.rewind_plan(cpA)) == ["a.txt"]         # «undo-<cpB>» → origen B → excluido
    st.db.execute("UPDATE checkpoints SET turn='raro' WHERE id=?", (undoB,))
    assert _paths(st.rewind_plan(cpA)) == ["a.txt"]         # irresoluble → excluido (conservador)


def test_la_migracion_añade_la_columna_a_un_almacen_existente(tmp_path):
    from app.core.db import open_db
    d = tmp_path / "store"; (d / "objects").mkdir(parents=True)
    db = open_db(d / "index.db", check_same_thread=False)
    db.executescript("""CREATE TABLE checkpoints(id INTEGER PRIMARY KEY, conv TEXT, turn TEXT, label TEXT, created REAL, pinned INTEGER NOT NULL DEFAULT 0);
                        INSERT INTO checkpoints(conv,turn,label,created) VALUES('A','t','',0);""")
    db.close()
    root = tmp_path / "ws"; root.mkdir()
    s = VersionStore(root, d)
    cols = [r[1] for r in s.db.execute("PRAGMA table_info(checkpoints)")]
    assert "origin" in cols
    assert s.checkpoints("A")[0]["id"] == 1
