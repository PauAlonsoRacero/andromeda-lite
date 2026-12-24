"""security/exec_config.py — ficheros de configuración que EJECUTAN código en el equipo de la persona (auditoría 3-dic #3, ampliado el 24-dic).

Escribir uno (aunque sea nuevo) deja un disparador que el IDE, direnv, pytest, git, npm, otro asistente o el CI ejecutan FUERA del sandbox.
`permissions.decide` pide aprobación para ellos en `ask`, `accept_edits` y `auto`. Lo que deje un COMANDO lo revisa execution/leftovers.py."""
from __future__ import annotations

import fnmatch
import unicodedata
from pathlib import Path

_NOMBRES = ("makefile", "gnumakefile", "package.json", "conftest.py", ".envrc", ".pre-commit-config.yaml", "pyproject.toml",
            "setup.py", "setup.cfg", "tox.ini", "noxfile.py", "dockerfile", "docker-compose*.yml", "docker-compose*.yaml",
            "compose*.yml", "compose*.yaml", ".gitlab-ci.yml", ".travis.yml", "jenkinsfile", "justfile", ".npmrc", ".yarnrc",
            ".yarnrc.yml", "sitecustomize.py", "usercustomize.py", ".gitattributes", ".gitmodules", "azure-pipelines.yml",
            # 24-dic: entornos, gestores, IDE y otros asistentes
            "pyvenv.cfg", "*.pth", "build.rs", "mise.toml", ".mise.toml", "lefthook.yml", "lefthook.yaml", ".lefthook.yml", ".lefthook.yaml",
            ".pnpmfile.cjs", ".pnp.cjs", "bunfig.toml", ".gitconfig", ".mcp.json", "opencode.json", "opencode.jsonc", ".aider.conf.yml",
            "*.code-workspace", "*.sublime-project", ".devcontainer.json", ".dir-locals.el", ".exrc", ".nvimrc", ".nvim.lua", ".vimrc",
            ".gdbinit", ".lldbinit", ".pdbrc", "build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts")
# Carpetas que un IDE, git u otro asistente lee y ejecuta por su cuenta: cualquier fichero dentro.
AUTO_DIRS = frozenset({".husky", ".githooks", ".vscode", ".devcontainer", ".idea", ".zed", ".fleet", ".claude", ".cursor", ".codex", ".gemini",
                       ".windsurf", ".continue", ".kiro", ".opencode", ".cline", ".roo", ".cargo"})
AUTO_NAMES = frozenset({".mcp.json", ".envrc", ".gitconfig", "sitecustomize.py", "usercustomize.py", "opencode.json", "opencode.jsonc",
                        ".devcontainer.json", ".pdbrc", ".gdbinit", ".lldbinit", ".exrc", ".nvimrc", ".nvim.lua", ".dir-locals.el"})
VENV_DIRS = frozenset({".venv", "venv"})
_SEGMENTOS = AUTO_DIRS | VENV_DIRS | {".circleci", ".yarn", ".tox", ".nox", ".direnv", "node_modules", "site-packages", "dist-packages"}
_PARES = ((".github", "workflows"), (".github", "actions"))                    # carpeta/subcarpeta consecutivas


def norm_name(x: str) -> str:
    """Nombre como lo ve un sistema que no distingue mayúsculas ni puntos finales; sin el flujo alternativo de NTFS (`x::$DATA`)."""
    return unicodedata.normalize("NFC", x).split(":", 1)[0].casefold().rstrip(". ")


def _partes(ruta: str) -> list[str]:
    return [norm_name(x) for x in str(ruta).replace("\\", "/").split("/") if x]


def toca_config_ejecutable(rutas: list[str]) -> str | None:
    """Nombre/segmento que dispara la regla en alguna de `rutas`, o None. La última parte también cuenta como carpeta: mover o copiar
    una carpeta a `.vscode` deja dentro lo mismo que escribirlo."""
    for r in rutas:
        partes = _partes(r)
        if not partes:
            continue
        for pat in _NOMBRES:
            if fnmatch.fnmatchcase(partes[-1], pat):
                return partes[-1]
        for p in partes:
            if p in _SEGMENTOS:
                return p
        for a, b in _PARES:
            if any(partes[i] == a and partes[i + 1] == b for i in range(len(partes) - 1)):
                return f"{a}/{b}"
    return None


def reales(rutas: list[str], root) -> list[str]:
    """Las rutas y, si pasan por un enlace de dentro del proyecto, también su destino real (`alias/x` → `.venv/x`)."""
    out = list(rutas)
    for r in rutas:
        try:
            base = Path(root).resolve()
            real = (base / r).resolve().relative_to(base).as_posix()
        except (OSError, ValueError, RuntimeError):
            continue
        if real not in out:
            out.append(real)
    return out


def en_entorno_python(rutas: list[str], root) -> bool:
    """¿Alguna ruta cae en un entorno de Python, se llame como se llame (lo dice su `pyvenv.cfg`)?"""
    for r in rutas:
        try:
            if any((Path(root) / p / "pyvenv.cfg").is_file() for p in Path(r).parents if str(p) != "."):
                return True
        except (OSError, ValueError):
            continue
    return False


def motivo(rutas: list[str], root) -> str | None:
    """Por qué hay que preguntar antes de escribir en `rutas`, o None."""
    cfg = toca_config_ejecutable(rutas) or ("entorno de Python" if en_entorno_python(rutas, root) else None)
    return f"escribe un archivo que otro programa ejecuta después (IDE, git, npm, Python, otro asistente o el CI): {cfg}" if cfg else None
