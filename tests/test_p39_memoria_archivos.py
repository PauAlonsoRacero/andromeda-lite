"""P39: memory_view/create/replace en memory/ del proyecto: traversal, symlink, >8 KB, replace ambiguo, incógnito, externo."""
import os

import pytest

from app.agent.tools import ToolContext, ToolError
from app.core import memory_files as mf


@pytest.fixture
def root(tmp_path):
    r = tmp_path / "memory"
    r.mkdir()
    return r


@pytest.mark.parametrize("ruta", ["../fuera.md", "/etc/passwd.md", "a/../../x.md", "C:/x.md", "nota.txt", ".oculto.md"])
def test_rutas_invalidas(root, ruta):
    with pytest.raises(mf.MemoryFileError):
        mf.create(root, ruta, "x")


@pytest.mark.skipif(os.name == "nt", reason="symlinks POSIX")
def test_symlink_rechazado(root, tmp_path):
    (tmp_path / "secreto.md").write_text("s")
    os.symlink(tmp_path / "secreto.md", root / "enlace.md")
    with pytest.raises(mf.MemoryFileError):
        mf.view(root, "enlace.md")
    os.symlink(tmp_path, root / "dir")
    with pytest.raises(mf.MemoryFileError):
        mf.create(root, "dir/x.md", "x")


def test_tope_8kb_y_100_archivos(root, monkeypatch):
    with pytest.raises(mf.MemoryFileError):
        mf.create(root, "grande.md", "x" * (8 * 1024 + 1))
    monkeypatch.setattr(mf, "MAX_FILES", 3)
    for i in range(3):
        mf.create(root, f"n{i}.md", "hola")
    with pytest.raises(mf.MemoryFileError):
        mf.create(root, "n9.md", "x")
    mf.create(root, "n1.md", "sobrescribir existente sí")


def test_replace_unico(root):
    mf.create(root, "progress.md", "- tarea A\n- tarea A\n- tarea B\n")
    with pytest.raises(mf.MemoryFileError, match="2 veces"):
        mf.replace(root, "progress.md", "tarea A", "hecha")
    with pytest.raises(mf.MemoryFileError, match="no aparece"):
        mf.replace(root, "progress.md", "tarea Z", "x")
    mf.replace(root, "progress.md", "tarea B", "tarea B (hecha)")
    assert "tarea B (hecha)" in (root / "progress.md").read_text()


def test_vista_con_numeros_y_tope(root):
    mf.create(root, "a.md", "\n".join(f"línea {i}" for i in range(1, 400)))
    v = mf.view(root, "a.md")
    assert v.startswith("   1\tlínea 1") and len(v) <= mf.MAX_VIEW + 100 and "recortado" in v
    assert mf.view(root, "a.md", [10, 11]) == "  10\tlínea 10\n  11\tlínea 11"
    assert "a.md" in mf.view(root, "")


def test_usuario_requiere_confirmacion(root):
    mf.create(root, "decisiones.md", "No usar git", origin="user", by="user")
    with pytest.raises(mf.MemoryFileError, match="confirmación"):
        mf.create(root, "decisiones.md", "otra cosa")
    mf.create(root, "decisiones.md", "otra cosa", confirm=True)


def test_origen_externo_fuera_del_indice_hasta_confirmar(root):
    mf.create(root, "progress.md", "# Progreso\n- hecho")
    mf.create(root, "web.md", "# Lo que dice una web", origin="externo")
    idx = mf.index_md(root)
    assert "progress.md" in idx and "web.md" not in idx and idx.splitlines()[1].startswith("- progress.md")
    mf.confirm(root, "web.md")
    assert "web.md" in mf.index_md(root)
    assert mf.index_md(root, incognito=True) == ""


def test_auditoria_con_diff(root):
    mf.create(root, "p.md", "uno")
    mf.replace(root, "p.md", "uno", "dos")
    from app.core.audit import AuditLog
    log = AuditLog(root.parent, "memory_audit.jsonl")
    ok, n = log.verify()
    assert ok and n == 2
    assert "+dos" in log.path.read_text()


def test_herramientas_incognito_y_sin_proyecto(tmp_path, monkeypatch):
    from app.agent.memory_tools import _t_mcreate, _t_mview
    with pytest.raises(ToolError):
        _t_mview(ToolContext(workspace=None, extra={"incognito": True, "project_id": "p1"}), {})
    with pytest.raises(ToolError, match="proyecto"):
        _t_mview(ToolContext(workspace=None, extra={}), {})
    monkeypatch.setattr(mf, "root_for", lambda pid: (tmp_path / "m").mkdir(exist_ok=True) or tmp_path / "m")
    _t_mcreate(ToolContext(workspace=None, extra={"project_id": "p1", "tainted": True}), {"path": "x.md", "file_text": "web"})
    assert mf._meta(tmp_path / "m")["x.md"]["origin"] == "externo"
