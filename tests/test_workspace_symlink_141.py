"""Fase 0.6 — una raíz de workspace bajo un enlace simbólico (macOS: /var → /private/var) debe funcionar."""
import os

import pytest

from app.core.workspace import Workspace, WorkspaceError


@pytest.fixture
def raiz_con_alias(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    alias = tmp_path / "alias"
    os.symlink(real, alias)
    return real, alias


def test_operaciones_con_raiz_bajo_enlace_simbolico(raiz_con_alias):
    real, alias = raiz_con_alias
    ws = Workspace(root=alias, versions=False)
    ws.write("a/b.txt", "hola")
    assert ws.read("a/b.txt") == "hola"
    assert ws.exists("a/b.txt")
    assert [f.path for f in ws.list() if not f.is_dir] == ["a/b.txt"]
    assert (real / "a/b.txt").read_text() == "hola"


def test_el_enlace_que_apunta_fuera_sigue_bloqueado(raiz_con_alias, tmp_path):
    real, alias = raiz_con_alias
    fuera = tmp_path / "fuera"
    fuera.mkdir()
    (fuera / "secreto.txt").write_text("x")
    os.symlink(fuera, real / "escape")
    ws = Workspace(root=alias, versions=False)
    with pytest.raises(WorkspaceError):
        ws.read("escape/secreto.txt")


def test_raiz_como_cadena(raiz_con_alias):
    _, alias = raiz_con_alias
    ws = Workspace(root=str(alias), versions=False)
    ws.write("x.md", "ok")
    assert ws.read("x.md") == "ok"
