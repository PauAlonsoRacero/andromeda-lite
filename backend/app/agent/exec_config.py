"""agent/exec_config.py — ficheros de configuración que EJECUTAN código en el equipo de la persona (auditoría 3-dic #3).

Escribir uno (aunque sea nuevo) deja un disparador que el IDE, direnv, pytest, git, npm o el CI ejecutan FUERA del sandbox.
`permissions.decide` pide aprobación para ellos en `ask` y en `accept_edits`, como ya hace con `.git`."""
from __future__ import annotations

import fnmatch
import unicodedata

_NOMBRES = ("makefile", "gnumakefile", "package.json", "conftest.py", ".envrc", ".pre-commit-config.yaml", "pyproject.toml",
            "setup.py", "setup.cfg", "tox.ini", "noxfile.py", "dockerfile", "docker-compose*.yml", "docker-compose*.yaml",
            "compose*.yml", "compose*.yaml", ".gitlab-ci.yml", ".travis.yml", "jenkinsfile", "justfile", ".npmrc", ".yarnrc",
            ".yarnrc.yml", "sitecustomize.py", "usercustomize.py", ".gitattributes", ".gitmodules", "azure-pipelines.yml")
_SEGMENTOS = (".husky", ".vscode", ".devcontainer", ".circleci", ".idea")      # cualquier fichero dentro
_PARES = ((".github", "workflows"), (".github", "actions"))                    # carpeta/subcarpeta consecutivas


def _norm(x: str) -> str:
    return unicodedata.normalize("NFC", x).casefold().rstrip(". ")


def toca_config_ejecutable(rutas: list[str]) -> str | None:
    """Nombre/segmento que dispara la regla en alguna de `rutas`, o None."""
    for r in rutas:
        partes = [_norm(x) for x in str(r).replace("\\", "/").split("/") if x]
        if not partes:
            continue
        nombre = partes[-1]
        for pat in _NOMBRES:
            if fnmatch.fnmatchcase(nombre, pat):
                return partes[-1]
        carpetas = partes[:-1]
        for seg in _SEGMENTOS:
            if seg in carpetas:
                return seg
        for a, b in _PARES:
            if any(carpetas[i] == a and carpetas[i + 1] == b for i in range(len(carpetas) - 1)):
                return f"{a}/{b}"
    return None
