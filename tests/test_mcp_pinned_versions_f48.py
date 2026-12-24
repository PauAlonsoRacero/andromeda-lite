"""F48 — Cada conector MCP lanza una versión EXACTA, nunca "la última publicada".

Sin esto cada arranque ejecuta el código más reciente del registro (cadena de
suministro, OWASP LLM03/ASI04), no el que se revisó. Este test es la puerta de
CI: subir una versión exige editar el YAML a propósito (y revisar el cambio).
"""
import re
from pathlib import Path

import pytest
import yaml

CFG = Path(__file__).resolve().parent.parent / "config" / "mcp_servers.yaml"
SERVERS = yaml.safe_load(CFG.read_text(encoding="utf-8"))["servers"]

_NPM = re.compile(r"^(@[\w.-]+/)?[\w.-]+@\d+\.\d+\.\d+([-+][\w.]+)?$")
_PY = re.compile(r"^[\w.-]+==\d[\w.]*$")


def _paquete(command):
    exe = Path(str(command[0])).name.lower()
    args = [str(a) for a in command[1:] if not str(a).startswith("-")]
    return exe, (args[0] if args else "")


def test_hay_conectores():
    assert len(SERVERS) >= 10


@pytest.mark.parametrize("sid", sorted(SERVERS))
def test_conector_con_version_exacta(sid):
    cfg = SERVERS[sid]
    texto = " ".join(map(str, cfg["command"])) + " " + str(cfg.get("install", ""))
    assert "@latest" not in texto, f"{sid}: usa @latest"
    exe, paquete = _paquete(cfg["command"])
    if exe.startswith("npx"):
        assert _NPM.match(paquete), f"{sid}: npm sin versión exacta: {paquete!r}"
    elif exe.startswith("uvx"):
        assert _PY.match(paquete), f"{sid}: paquete Python sin '==versión': {paquete!r}"
    else:
        pytest.fail(f"{sid}: runtime inesperado {exe!r}")


@pytest.mark.parametrize("sid", sorted(SERVERS))
def test_install_coincide_con_command(sid):
    """El texto que ve el usuario ("install") fija la misma versión que se lanza."""
    cfg = SERVERS[sid]
    _, paquete = _paquete(cfg["command"])
    assert paquete in str(cfg["install"]), f"{sid}: install no coincide con command"
