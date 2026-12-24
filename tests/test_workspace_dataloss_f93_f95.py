"""F93–F95 + F10 + F14 — sobrescribir, mover y restaurar no pierden datos."""
import os

import pytest

from app.core import workspace as wsmod
from app.core.workspace import Workspace, WorkspaceError


@pytest.fixture
def w(tmp_path):
    ws = Workspace(root=tmp_path.resolve())
    ws.db_rows = lambda: [dict(zip(("before",), r, strict=True)) for r in ws.versions.db.execute(
        "SELECT before FROM changes ORDER BY id")]
    return ws


def _historial(w, rel=None):
    """Contenido de las versiones previas guardadas (almacén de versiones, §4.26)."""
    filas = w.db_rows() if rel is None else w.versions.history(rel)
    return [w.versions.get(f["before"]).decode() for f in filas if f["before"]]


# ── F93 ─────────────────────────────────────────────────────────────────────
def test_f93_sobrescribir_conserva_la_version_anterior(w):
    w.write("a.txt", "versión 1 importante")
    w.write("a.txt", "versión 2")
    assert (w.root / "a.txt").read_text() == "versión 2"
    assert _historial(w) == ["versión 1 importante"]


def test_f93_escritura_identica_no_crea_version(w):
    w.write("a.txt", "igual")
    w.write("a.txt", "igual")
    assert _historial(w) == []


def test_f93_primera_escritura_no_crea_version(w):
    w.write("a.txt", "nuevo")
    assert _historial(w) == []


def test_f93_historial_con_tope_por_puntos(w):
    for i in range(30):
        w.write("a.txt", f"v{i}")
    w.versions.gc(keep=10)
    antes = _historial(w)
    assert len(antes) == 10 and "v28" in antes and "v0" not in antes


def test_f93_el_historial_no_se_lista_ni_se_toca_desde_fuera(w):
    w.write("a.txt", "1")
    w.write("a.txt", "2")
    assert not any(".andromeda_history" in f.path for f in w.list())
    assert not (w.root / ".andromeda_history").exists()      # el historial vive fuera del proyecto
    with pytest.raises(WorkspaceError):
        w.read(".andromeda_history/x")
    with pytest.raises(WorkspaceError):
        w.write(".andromeda_history/x.txt", "x")


def test_f93_fallo_a_mitad_deja_el_original_y_ningun_temporal(w, monkeypatch):
    w.write("a.txt", "original")

    def boom(src, dst):
        raise OSError("disco lleno")

    monkeypatch.setattr(wsmod.os, "replace", boom)
    with pytest.raises(OSError):
        w.write("a.txt", "nuevo contenido")
    monkeypatch.undo()
    assert (w.root / "a.txt").read_text() == "original"
    assert [p.name for p in w.root.iterdir() if p.name.endswith(".tmp") or ".tmp" in p.name or "andromeda-tmp" in p.name] == []


# ── F10 ─────────────────────────────────────────────────────────────────────
def test_f10_write_usa_escritura_atomica(w, monkeypatch):
    llamadas = []
    real = wsmod.os.replace
    monkeypatch.setattr(wsmod.os, "replace", lambda a, b: (llamadas.append((a, b)), real(a, b))[1])
    w.write("b.txt", "x")
    al_archivo = [c for c in llamadas if str(c[1]).endswith("b.txt")]
    assert len(al_archivo) == 1 and ".andromeda-tmp-" in str(al_archivo[0][0])


# ── F94 ─────────────────────────────────────────────────────────────────────
def test_f94_mover_sobre_existente_da_error_y_no_pierde_nada(w):
    w.write("a.txt", "contenido A")
    w.write("b.txt", "contenido B original")
    with pytest.raises(WorkspaceError):
        w.move("a.txt", "b.txt")
    assert (w.root / "a.txt").read_text() == "contenido A"
    assert (w.root / "b.txt").read_text() == "contenido B original"


def test_f94_overwrite_guarda_antes_el_destino(w):
    w.write("a.txt", "contenido A")
    w.write("b.txt", "contenido B original")
    w.move("a.txt", "b.txt", overwrite=True)
    assert (w.root / "b.txt").read_text() == "contenido A"
    assert not (w.root / "a.txt").exists()
    assert "contenido B original" in _historial(w)


def test_f94_mover_a_destino_libre_sigue_funcionando(w):
    w.write("a.txt", "x")
    info = w.move("a.txt", "sub/c.txt")
    assert info.path == "sub/c.txt" and (w.root / "sub" / "c.txt").read_text() == "x"


def test_f94_overwrite_no_pisa_carpetas(w):
    w.write("a.txt", "x")
    w.mkdir("dir")
    w.write("dir/dentro.txt", "no perder")
    with pytest.raises(WorkspaceError):
        w.move("a.txt", "dir", overwrite=True)
    assert (w.root / "dir" / "dentro.txt").read_text() == "no perder"


def test_f94_endpoint_move_no_pisa_por_defecto(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path))
    from fastapi.testclient import TestClient
    from app import create_app
    (tmp_path / "a.txt").write_text("A")
    (tmp_path / "b.txt").write_text("B")
    with TestClient(create_app()) as c:
        r = c.post("/api/files/move", json={"src": "a.txt", "dst": "b.txt"})
        assert r.status_code == 400
        assert (tmp_path / "b.txt").read_text() == "B"
        r = c.post("/api/files/move", json={"src": "a.txt", "dst": "b.txt", "overwrite": True})
        assert r.status_code == 200 and (tmp_path / "b.txt").read_text() == "A"


# ── F95 ─────────────────────────────────────────────────────────────────────
def test_f95_restaurar_no_pisa_un_archivo_mas_nuevo(w):
    w.write("c.txt", "original c")
    tid = w.delete("c.txt")["trash_id"]
    w.write("c.txt", "NUEVO c creado después")
    info = w.restore(tid)
    assert (w.root / "c.txt").read_text() == "NUEVO c creado después"
    assert info.path == "c (restaurado).txt"
    assert (w.root / "c (restaurado).txt").read_text() == "original c"


def test_f95_restaurar_dos_veces_con_conflicto_no_pierde_ninguno(w):
    w.write("c.txt", "uno")
    t1 = w.delete("c.txt")["trash_id"]
    w.write("c.txt", "dos")
    t2 = w.delete("c.txt")["trash_id"]
    w.write("c.txt", "tres")
    w.restore(t1)
    w.restore(t2)
    vistos = {p.read_text() for p in w.root.glob("c*.txt")}
    assert vistos == {"uno", "dos", "tres"}


def test_f95_sin_conflicto_restaura_en_su_sitio(w):
    w.write("d/e.txt", "x")
    tid = w.delete("d/e.txt")["trash_id"]
    info = w.restore(tid)
    assert info.path == "d/e.txt"


def test_f95_con_dest_explicito_ocupado_tampoco_pisa(w):
    w.write("c.txt", "orig")
    tid = w.delete("c.txt")["trash_id"]
    w.write("otro.txt", "no tocar")
    w.restore(tid, "otro.txt")
    assert (w.root / "otro.txt").read_text() == "no tocar"


# ── F14 ─────────────────────────────────────────────────────────────────────
def test_f14_list_ignora_node_modules_y_git(w):
    w.write("src/app.js", "x")
    w.write("node_modules/pkg/index.js", "x")
    w.write(".git/config", "x")
    rutas = [f.path for f in w.list()]
    assert "src/app.js" in rutas
    assert not any(r.startswith(("node_modules", ".git")) for r in rutas)


def test_papelera_dos_borrados_del_mismo_nombre_en_el_mismo_ms(w, monkeypatch):
    """Antes el trash_id (milisegundos) colisionaba y el 2º borrado pisaba al 1º."""
    monkeypatch.setattr(wsmod.time, "time", lambda: 1_700_000_000.0)
    w.write("x.txt", "primero")
    t1 = w.delete("x.txt")["trash_id"]
    w.write("x.txt", "segundo")
    t2 = w.delete("x.txt")["trash_id"]
    assert t1 != t2
    w.restore(t1)
    w.restore(t2)
    assert {p.read_text() for p in w.root.glob("x*.txt")} == {"primero", "segundo"}
