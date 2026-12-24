"""MAS-05: workspaces y recursos con sandbox. Escritura solo en lo propio; symlink y traversal bloqueados; shell también."""
import os

import pytest

from app.agent.mas_workspace import ResourceError, TaskWorkspace


@pytest.fixture
def ws(tmp_path):
    (tmp_path / "src" / "api").mkdir(parents=True)
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "a.md").write_text("a", encoding="utf-8")
    return TaskWorkspace(tmp_path, owned=["src/api"])


def test_escribe_solo_en_lo_propio(ws, tmp_path):
    ws.write_text("src/api/x.py", "ok")
    assert (tmp_path / "src/api/x.py").read_text() == "ok"
    with pytest.raises(ResourceError, match="no pertenece"):
        ws.write_text("docs/a.md", "pisado")
    assert (tmp_path / "docs/a.md").read_text() == "a"
    assert ws.read_text("docs/a.md") == "a"                       # leer dentro de la raíz sí


def test_traversal_y_absolutas(ws):
    for bad in ("../fuera.txt", "src/../../x", "/etc/passwd", "C:/Windows/x"):
        with pytest.raises(ResourceError):
            ws.resolve(bad)


@pytest.mark.skipif(os.name == "nt", reason="symlinks")
def test_symlink_que_sale_bloqueado(ws, tmp_path_factory, tmp_path):
    fuera = tmp_path_factory.mktemp("fuera")
    (fuera / "secreto.txt").write_text("s", encoding="utf-8")
    os.symlink(fuera, tmp_path / "src" / "api" / "enlace")
    with pytest.raises(ResourceError):
        ws.read_text("src/api/enlace/secreto.txt")
    with pytest.raises(ResourceError):
        ws.write_text("src/api/enlace/nuevo.txt", "x")
    assert not (fuera / "nuevo.txt").exists()


def test_shell_bloqueado_fuera_de_rutas(ws):
    for argv in (["cat", "/etc/passwd"], ["cat", "../x"], ["cp", "a", "~/b"], ["dd", "of=/dev/sda"], ["tool", "--out=../../z"]):
        with pytest.raises(ResourceError):
            ws.check_argv(argv)
    assert ws.check_argv(["ls", "-la", "src/api"]) == ["ls", "-la", "src/api"]
    assert ws.check_argv(["curl", "https://example.org/x"])       # una URL no es una ruta


def test_shell_argv_se_envuelve_en_el_sandbox(ws):
    out = ws.shell_argv(["ls", "src"])
    assert out[-2:] == ["ls", "src"]


def test_recursos_legibles_acotados(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    (tmp_path / "b" / "f.txt").write_text("b", encoding="utf-8")
    w = TaskWorkspace(tmp_path, owned=["a"], readable=["a"])
    with pytest.raises(ResourceError, match="legibles"):
        w.read_text("b/f.txt")
