"""AME-028: un proyecto dentro de rutas de secretos o datos internos se RECHAZA (no se exceptúa la denegación)."""
import os
from pathlib import Path

import pytest

from app.agent import sandbox
from app.core import sensitive_paths as sp


@pytest.fixture
def casa(tmp_path, monkeypatch):
    h = tmp_path / "casa"
    (h / ".ssh").mkdir(parents=True)
    (h / ".ssh" / "canario").write_text("secreto-sintetico")
    (h / "proy").mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: h))
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    (tmp_path / "datos" / "projects" / "p1" / "files").mkdir(parents=True)
    return h


def test_dentro_de_ssh_se_rechaza(casa):
    assert sp.refuse_project_root(casa / ".ssh", homes=[casa])
    assert sp.refuse_project_root(casa / ".ssh" / "sub", homes=[casa])
    with pytest.raises(sandbox.SandboxRootRefused):
        sandbox.seatbelt_profile(casa / ".ssh", home=str(casa))
    with pytest.raises(sandbox.SandboxRootRefused):
        sandbox._bwrap_masks([str(casa / ".ssh")])


def test_symlink_y_mayusculas(casa, tmp_path):
    enlace = tmp_path / "enlace"
    os.symlink(casa / ".ssh", enlace)
    assert sp.refuse_project_root(enlace, homes=[casa])
    assert sp.refuse_project_root(str(casa / ".SSH"), homes=[casa], case_insensitive=True)
    assert sp.refuse_project_root(str(casa / ".SSH"), homes=[casa], case_insensitive=False) is None


def test_datos_internos_rechazados_salvo_workspace_de_proyectos(casa, tmp_path):
    datos = tmp_path / "datos"
    assert sp.refuse_project_root(datos)
    assert sp.refuse_project_root(datos / "secrets")
    assert sp.refuse_project_root(datos / "projects" / "p1" / "files") is None
    with pytest.raises(sandbox.SandboxRootRefused):
        sandbox._bwrap_masks([str(datos)])


def test_proyecto_normal_y_home_como_proyecto(casa):
    assert sp.refuse_project_root(casa / "proy", homes=[casa]) is None
    assert sp.refuse_project_root(casa, homes=[casa]) is None            # HOME entero: se admite, y se tapan sus secretos
    prof = sandbox.seatbelt_profile(casa, home=str(casa))
    assert f'(subpath "{casa.resolve()}/.ssh")' in prof
    m = sandbox._bwrap_masks([str(casa)])
    assert str((casa / ".ssh").resolve()) in m


def test_no_hay_override_en_la_firma():
    import inspect
    for f in (sp.refuse_project_root, sandbox.seatbelt_profile, sandbox._bwrap_masks, sandbox.wrap_argv):
        assert not [n for n in inspect.signature(f).parameters if "allow" in n or "override" in n or "force" in n]
