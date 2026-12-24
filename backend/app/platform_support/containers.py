"""Detección de la herramienta de contenedores disponible en el host."""

import shutil


def container_engine(which=shutil.which) -> str | None:
    for e in ("docker", "podman"):
        if which(e):
            return e
    return None
