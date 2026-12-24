"""Sockets Unix desde un proceso aislado en macOS (Seatbelt).

Un socket Unix también es una salida: por él atienden procesos SIN aislar. Sin red solo se conecta a los del propio proyecto y a
los que crean las herramientas en la carpeta temporal (multiprocessing, tsx, pytest…).
"""
from __future__ import annotations

import os
import re

_TEMPORAL = r"^/private/(tmp|var/folders/[^/]+/[^/]+/T)/"
_PROPIOS = _TEMPORAL + r"(tmp[a-z0-9_]+|pymp-[^/]+|listener-[^/]+|tsx-[0-9]+|pytest-of-[^/]+|node-[^/]+|vite[^/]*)(/|$)"
_MOTORES = r"/(docker[^/]*|containerd[^/]*|podman[^/]*|buildkitd)[.](raw[.])?sock$"


def _q(ruta: str) -> str:
    if re.search(r"[\x00-\x1f]", ruta):
        raise ValueError("ruta con caracteres de control")
    return '"' + ruta.replace("\\", "\\\\").replace('"', '\\"') + '"'


def reglas(red: bool, raices: list[str]) -> list[str]:
    return [motores()] if red else sin_red([os.path.realpath(r) for r in raices])


def sin_red(raices: list[str]) -> list[str]:
    """Reglas SBPL (van después de `(allow default)`; las posteriores ganan). `raices`: rutas ya resueltas."""
    propias = " ".join(f"(subpath {_q(r)})" for r in raices)
    return ["(deny network*)",
            "(allow network-bind network-inbound (local unix-socket))",
            f'(allow network-outbound {propias} (regex #"{_PROPIOS}"))', motores()]


def motores() -> str:
    """El motor de contenedores puede montar cualquier carpeta del equipo: no se alcanza ni con la red permitida."""
    return f'(deny network-outbound (regex #"{_MOTORES}"))'
