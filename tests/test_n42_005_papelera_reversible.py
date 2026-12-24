"""N42-005 — la papelera codifica la ruta de forma INYECTIVA y versionada: `a~b.txt` y `a/b.txt` ya no comparten representación;
las entradas antiguas ambiguas piden un destino; restaurar nunca pisa lo que haya ahora."""
import pytest

from app.core.workspace import Workspace, WorkspaceError


@pytest.fixture
def w(tmp_path):
    return Workspace(root=tmp_path.resolve())


@pytest.mark.parametrize("rel", ["a~b.txt", "a/b.txt", "x/y~z/w.txt", "100%.txt", "a%7Eb.txt", "p%/q~.md", "a__b/c__d.txt",
                                 "carpeta/ñandú ☃.txt", "~inicio.txt", "fin~", "a/~/b.txt"])
def test_ida_y_vuelta_exacta(w, rel):
    w.write(rel, "contenido " + rel)
    tid = w.delete(rel)["trash_id"]
    assert not (w.root / rel).exists()
    info = w.restore(tid)
    assert info.path == rel and (w.root / rel).read_text() == "contenido " + rel


def test_dos_rutas_que_antes_colisionaban_se_restauran_cada_una_en_su_sitio(w):
    w.write("a~b.txt", "tilde"); w.write("a/b.txt", "subcarpeta")
    t1 = w.delete("a~b.txt")["trash_id"]; t2 = w.delete("a/b.txt")["trash_id"]
    assert t1 != t2
    w.restore(t2); w.restore(t1)
    assert (w.root / "a~b.txt").read_text() == "tilde" and (w.root / "a/b.txt").read_text() == "subcarpeta"


def test_restaurar_no_pisa_lo_nuevo(w):
    w.write("a.txt", "viejo"); tid = w.delete("a.txt")["trash_id"]
    w.write("a.txt", "nuevo")
    info = w.restore(tid)
    assert info.path != "a.txt" and (w.root / "a.txt").read_text() == "nuevo"


def test_legado_ambiguo_pide_destino(w):
    trash = w.root / ".andromeda_trash"; trash.mkdir()
    (trash / "1700000000000__a~b.txt").write_text("¿tilde o carpeta?")
    with pytest.raises(WorkspaceError, match="destino"):
        w.restore("1700000000000__a~b.txt")
    assert (trash / "1700000000000__a~b.txt").exists()                      # sigue en la papelera
    info = w.restore("1700000000000__a~b.txt", "a/b.txt")
    assert info.path == "a/b.txt" and (w.root / "a/b.txt").read_text() == "¿tilde o carpeta?"


def test_legado_sin_tilde_no_es_ambiguo(w):
    trash = w.root / ".andromeda_trash"; trash.mkdir()
    (trash / "1700000000001__plano.txt").write_text("x")
    assert w.restore("1700000000001__plano.txt").path == "plano.txt"


def test_el_destino_sigue_confinado_al_workspace(w):
    w.write("a.txt", "x"); tid = w.delete("a.txt")["trash_id"]
    with pytest.raises(WorkspaceError):
        w.restore(tid, "../fuera.txt")
    with pytest.raises(WorkspaceError):
        w.restore("../" + tid)


def test_codificacion_defectuosa_no_se_restaura_a_ciegas(w):
    trash = w.root / ".andromeda_trash"; trash.mkdir()
    (trash / "1700000000002.v2__a%ZZ").write_text("x")                       # percent-encoding inválido
    with pytest.raises(WorkspaceError):
        w.restore("1700000000002.v2__a%ZZ")
