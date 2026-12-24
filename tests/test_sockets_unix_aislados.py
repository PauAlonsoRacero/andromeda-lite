"""Un comando aislado y sin red solo habla con los sockets Unix de su proyecto y de la carpeta temporal."""
import os
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest
from app.execution import cli_runner, sandbox

solo_mac = pytest.mark.skipif(sys.platform != "darwin" or not os.path.exists("/usr/bin/sandbox-exec"), reason="Seatbelt solo existe en macOS")
CONECTA = "import socket,sys; socket.socket(socket.AF_UNIX).connect(sys.argv[1]); print('LLEGA')"


@pytest.fixture
def corto():
    """Las rutas de los sockets tienen un tope de ~100 caracteres: carpetas cortas, fuera de las temporales."""
    d = Path(tempfile.mkdtemp(prefix="u-", dir="/Users/Shared" if sys.platform == "darwin" else None))
    yield d
    shutil.rmtree(d, ignore_errors=True)


def _llega(perfil: str, ruta: Path) -> bool:
    s = socket.socket(socket.AF_UNIX)
    s.bind(str(ruta))
    s.listen(1)
    try:
        r = subprocess.run(["/usr/bin/sandbox-exec", "-p", perfil, sys.executable, "-c", CONECTA, str(ruta)], capture_output=True, text=True, timeout=60)
        assert "LLEGA" in r.stdout or "PermissionError" in r.stderr, r.stderr
        return "LLEGA" in r.stdout
    finally:
        s.close()
        ruta.unlink()


@solo_mac
@pytest.mark.parametrize("solo_lectura", [False, True])
def test_sin_red_solo_sockets_propios(corto, solo_lectura):
    proy, fuera = corto / "p", corto / "f"
    proy.mkdir()
    fuera.mkdir()
    perfil = sandbox.seatbelt_profile(proy, network=False, read_only=solo_lectura)
    assert not _llega(perfil, fuera / "docker.sock")
    assert not _llega(perfil, fuera / "agente.sock")
    assert not _llega(perfil, Path(f"/private/tmp/tmux-u{os.getpid()}"))                  # otros programas también dejan sockets en /tmp
    assert _llega(perfil, proy / "app.sock")
    with tempfile.TemporaryDirectory(prefix="pymp-", dir="/tmp") as t:
        assert _llega(perfil, Path(t).resolve() / "s")


@solo_mac
def test_con_red_tampoco_llega_al_motor_de_contenedores(corto):
    perfil = sandbox.seatbelt_profile(corto / "p", network=True)
    assert not _llega(perfil, corto / "docker.sock")
    assert _llega(perfil, corto / "otro.sock")


@solo_mac
def test_cli_sin_red(corto):
    (corto / "p").mkdir()
    perfil = cli_runner.seatbelt_profile(corto / "p", {"binary": "x", "network": False})
    assert not _llega(perfil, corto / "agente.sock") and _llega(perfil, corto / "p" / "s")


def test_el_perfil_no_abre_todos_los_sockets(tmp_path):
    for p in (sandbox.seatbelt_profile(tmp_path, network=False), cli_runner.seatbelt_profile(tmp_path, {"binary": "x", "network": False})):
        assert "(allow network* (local unix))" not in p and "(deny network*)" in p
