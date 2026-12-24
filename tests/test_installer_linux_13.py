"""packaging/install-linux.sh: sintaxis y comandos por gestor de paquetes (sin instalar nada)."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest

SH = Path(__file__).resolve().parent.parent / "packaging" / "install-linux.sh"
pytestmark = pytest.mark.skipif(shutil.which("bash") is None, reason="sin bash")


def _run(pm, extra_path=None):
    env = {**os.environ, "ANDROMEDA_PKG_MANAGER": pm, "PATH": "/nonexistent-bin:/usr/bin:/bin"}
    return subprocess.run(["bash", str(SH), "--dry-run", "--no-doctor"], capture_output=True, text=True, env=env, timeout=30)


def test_sintaxis():
    assert subprocess.run(["bash", "-n", str(SH)]).returncode == 0


@pytest.mark.parametrize("pm,esperado", [("apt", "apt-get install -y bubblewrap"), ("dnf", "dnf install -y bubblewrap"),
                                         ("pacman", "pacman -S --noconfirm bubblewrap"), ("zypper", "install bubblewrap"),
                                         ("apk", "apk add bubblewrap")])
def test_comando_por_gestor(pm, esperado):
    r = _run(pm)
    assert r.returncode == 0
    if shutil.which("bwrap"):
        assert "ya está instalado" in r.stdout
    else:
        assert esperado in r.stdout and "dry-run" in r.stdout


def test_gestor_desconocido_falla_con_mensaje():
    r = _run("nada")
    assert r.returncode == 1 and "bubblewrap" in r.stderr


def test_opcion_desconocida():
    r = subprocess.run(["bash", str(SH), "--x"], capture_output=True, text=True)
    assert r.returncode == 2
