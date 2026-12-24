"""N42-004 / N42-008 — move con overwrite y registro durable del historial.

004: el destino NO se quita antes de validar el origen; si algo falla, ambos paths siguen como estaban.
008: la mutación en disco va precedida de un journal de intención; si falla el registro o el proceso muere
entre fases, el siguiente acceso reconcilia (sin repetir la operación) y deja una fila de cambio.
"""
import hashlib
import os

import pytest

from app.core import version_store as vs
from app.core.version_store import VersionError, VersionStore


@pytest.fixture
def st(tmp_path):
    root = tmp_path / "ws"
    root.mkdir()
    return VersionStore(root, tmp_path / "store")


def _n(st, q="SELECT COUNT(*) FROM changes"):
    return st.db.execute(q).fetchone()[0]


# ── N42-004 ─────────────────────────────────────────────────────────────────
def test_move_overwrite_origen_demasiado_grande_conserva_ambos(st, monkeypatch):
    cp = st.begin("c", "t")
    (st.root / "src.txt").write_bytes(b"x" * 64)
    (st.root / "dst.txt").write_bytes(b"destino")
    monkeypatch.setattr(vs, "MAX_FILE_BYTES", 10)
    with pytest.raises(VersionError):
        st.move(cp, "src.txt", "dst.txt", overwrite=True)
    assert (st.root / "src.txt").read_bytes() == b"x" * 64
    assert (st.root / "dst.txt").read_bytes() == b"destino"
    assert _n(st) == 0


def test_move_overwrite_origen_hardlink_conserva_ambos(st):
    cp = st.begin("c", "t")
    (st.root / "src.txt").write_bytes(b"origen")
    os.link(st.root / "src.txt", st.root / "enlace.txt")
    (st.root / "dst.txt").write_bytes(b"destino")
    with pytest.raises(VersionError):
        st.move(cp, "src.txt", "dst.txt", overwrite=True)
    assert (st.root / "dst.txt").read_bytes() == b"destino"
    assert (st.root / "src.txt").exists()
    assert _n(st) == 0


def test_move_overwrite_ok_guarda_destino_y_se_puede_deshacer(st):
    cp = st.begin("c", "t")
    (st.root / "src.txt").write_bytes(b"origen")
    (st.root / "dst.txt").write_bytes(b"destino")
    st.move(cp, "src.txt", "dst.txt", overwrite=True)
    assert (st.root / "dst.txt").read_bytes() == b"origen"
    assert not (st.root / "src.txt").exists()
    assert [r["op"] for r in st.changes(cp)] == ["delete", "move"]
    res = st.restore(cp)
    assert res["conflicts"] == []
    assert (st.root / "src.txt").read_bytes() == b"origen"
    assert (st.root / "dst.txt").read_bytes() == b"destino"


def test_move_sin_overwrite_sigue_rechazando_destino_existente(st):
    cp = st.begin("c", "t")
    (st.root / "a").write_bytes(b"1")
    (st.root / "b").write_bytes(b"2")
    with pytest.raises(VersionError):
        st.move(cp, "a", "b")


def test_workspace_move_overwrite_origen_grande_no_deja_destino_ausente(tmp_path, monkeypatch):
    from app.core.workspace import Workspace, WorkspaceError
    w = Workspace(root=tmp_path.resolve())
    (tmp_path / "src.txt").write_bytes(b"x" * 64)
    (tmp_path / "dst.txt").write_bytes(b"destino")
    monkeypatch.setattr(vs, "MAX_FILE_BYTES", 10)
    with pytest.raises(WorkspaceError):
        w.move("src.txt", "dst.txt", overwrite=True)
    assert (tmp_path / "dst.txt").read_bytes() == b"destino"
    assert (tmp_path / "src.txt").exists()


# ── N42-008 ─────────────────────────────────────────────────────────────────
def _falla_record(st, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("disco lleno simulado")
    monkeypatch.setattr(st, "_record", boom)


def test_write_con_fallo_de_registro_se_reconcilia_al_siguiente_acceso(st, monkeypatch):
    cp = st.begin("c", "t")
    (st.root / "a.txt").write_bytes(b"antes")
    orig = st._record
    _falla_record(st, monkeypatch)
    with pytest.raises(RuntimeError):
        st.write(cp, "a.txt", b"despues")
    assert (st.root / "a.txt").read_bytes() == b"despues"
    assert _n(st, "SELECT COUNT(*) FROM pending") == 1            # intención durable
    monkeypatch.setattr(st, "_record", orig)
    with st._op():                                                 # siguiente acceso: reconcilia
        pass
    ch = st.changes(cp)
    assert len(ch) == 1 and ch[0]["op"] == "modify"
    assert st.get(ch[0]["before"]) == b"antes" and st.get(ch[0]["after"]) == b"despues"
    assert _n(st, "SELECT COUNT(*) FROM pending") == 0
    assert st.restore(cp)["conflicts"] == []
    assert (st.root / "a.txt").read_bytes() == b"antes"


def test_delete_y_move_con_fallo_de_registro_se_reconcilian(st, monkeypatch):
    cp = st.begin("c", "t")
    (st.root / "d.txt").write_bytes(b"d")
    (st.root / "m.txt").write_bytes(b"m")
    orig = st._record
    _falla_record(st, monkeypatch)
    with pytest.raises(RuntimeError):
        st.delete(cp, "d.txt")
    with pytest.raises(RuntimeError):
        st.move(cp, "m.txt", "m2.txt")
    monkeypatch.setattr(st, "_record", orig)
    with st._op():
        pass
    assert sorted(r["op"] for r in st.changes(cp)) == ["delete", "move"]


def test_reinicio_entre_fases_reconcilia_al_abrir(st, tmp_path, monkeypatch):
    cp = st.begin("c", "t")
    _falla_record(st, monkeypatch)
    with pytest.raises(RuntimeError):
        st.write(cp, "nuevo.txt", b"hola")
    st.db.close()
    st2 = VersionStore(st.root, tmp_path / "store")               # "reinicio"
    ch = st2.changes(cp)
    assert [(r["path"], r["op"]) for r in ch] == [("nuevo.txt", "create")]


def test_si_el_efecto_no_ocurrio_no_se_inventa_cambio(st, monkeypatch):
    cp = st.begin("c", "t")
    (st.root / "a.txt").write_bytes(b"antes")
    def falla_disco(*a, **k):
        raise OSError("sin espacio")
    monkeypatch.setattr(vs, "atomic_write", falla_disco)
    with pytest.raises(OSError):
        st.write(cp, "a.txt", b"despues")
    assert (st.root / "a.txt").read_bytes() == b"antes"
    assert _n(st, "SELECT COUNT(*) FROM pending") == 0
    assert _n(st) == 0


def test_edicion_humana_posterior_no_se_registra_como_cambio_del_agente(st, monkeypatch):
    cp = st.begin("c", "t")
    (st.root / "a.txt").write_bytes(b"antes")
    orig = st._record
    _falla_record(st, monkeypatch)
    with pytest.raises(RuntimeError):
        st.write(cp, "a.txt", b"agente")
    (st.root / "a.txt").write_bytes(b"humano")                     # cambia a mano antes de reconciliar
    monkeypatch.setattr(st, "_record", orig)
    with st._op():
        pass
    assert st.changes(cp) == []
    assert (st.root / "a.txt").read_bytes() == b"humano"
    assert _n(st, "SELECT COUNT(*) FROM pending") == 0


def test_checkpoint_inexistente_se_rechaza_antes_de_mutar(st):
    (st.root / "a.txt").write_bytes(b"antes")
    with pytest.raises(VersionError):
        st.write(999, "a.txt", b"despues")
    with pytest.raises(VersionError):
        st.delete(999, "a.txt")
    assert (st.root / "a.txt").read_bytes() == b"antes"
    with pytest.raises(VersionError):
        st.write(999, "n.txt", b"x")
    assert not (st.root / "n.txt").exists()


def test_reconciliar_no_duplica_si_se_repite(st, monkeypatch):
    cp = st.begin("c", "t")
    orig = st._record
    _falla_record(st, monkeypatch)
    with pytest.raises(RuntimeError):
        st.write(cp, "a.txt", b"1")
    monkeypatch.setattr(st, "_record", orig)
    for _ in range(3):
        with st._op():
            pass
    assert _n(st) == 1
