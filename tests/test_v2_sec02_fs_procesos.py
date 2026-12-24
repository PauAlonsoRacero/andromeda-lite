"""V2-SEC-02: controles de filesystem que N3-004/005/006/026 y N42-* no cubrían (spill por symlink, apertura sin seguir enlaces,
nombres reservados con otra capitalización/Unicode). Canarios ficticios; sin rutas privilegiadas."""
import os

import pytest

from app.core.workspace import Workspace, WorkspaceError, _resolve_inside

symlinks = pytest.mark.skipif(not hasattr(os, "symlink") or os.name == "nt", reason="symlinks POSIX")


@symlinks
def test_spill_no_escribe_ni_purga_fuera_si_tool_output_es_un_symlink(tmp_path, monkeypatch):
    from app.mcp import spill
    ws, fuera = tmp_path / "ws", tmp_path / "fuera"
    (ws / ".andromeda").mkdir(parents=True)
    fuera.mkdir()
    viejo = fuera / "ajeno.txt"
    viejo.write_text("CANARIO-AJENO", encoding="utf-8")
    os.utime(viejo, (1, 1))                                   # muy antiguo: purge() lo borraría
    os.symlink(fuera, ws / ".andromeda" / "tool-output")
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(ws))
    texto, rel = spill.maybe_spill("x" * 20000, "t", 100)
    assert rel is None and viejo.exists()                      # degrada a recorte, no sigue el enlace
    assert [p.name for p in fuera.iterdir()] == ["ajeno.txt"]


@symlinks
def test_apertura_final_no_sigue_symlink_intercambiado(tmp_path):
    from app.core.workspace import _open_rb
    (tmp_path / "real.txt").write_text("hola", encoding="utf-8")
    os.symlink(tmp_path / "real.txt", tmp_path / "enlace.txt")
    with _open_rb(tmp_path / "real.txt") as f:
        assert f.read() == b"hola"
    with pytest.raises(WorkspaceError):
        _open_rb(tmp_path / "enlace.txt")                      # la ruta ya resuelta no debe ser un enlace al abrir


@symlinks
def test_read_de_symlink_fuera_sigue_bloqueado(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    (tmp_path / "secreto.txt").write_text("CANARIO-SECRETO", encoding="utf-8")
    os.symlink(tmp_path / "secreto.txt", ws / "l.txt")
    with pytest.raises(WorkspaceError):
        Workspace(root=ws).read("l.txt")


def test_reservadas_con_otra_capitalizacion_y_unicode(tmp_path):
    (tmp_path / ".andromeda_trash").mkdir()
    for nombre in (".ANDROMEDA_TRASH/x", ".Andromeda_History/x"):
        with pytest.raises(WorkspaceError):
            _resolve_inside(tmp_path, nombre)


def test_unc_y_absolutas_alternativas_rechazadas(tmp_path):
    for r in ("\\\\servidor\\share\\x", "//servidor/share/x", "C:\\Windows\\x", "/etc/passwd"):
        with pytest.raises(WorkspaceError):
            _resolve_inside(tmp_path, r)
