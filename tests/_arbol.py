"""Recorrido del repositorio para los tests de higiene: poda las carpetas enormes SIN entrar (rglob recorre 74 k archivos)."""
from __future__ import annotations

import fnmatch
import os
from collections.abc import Iterable, Iterator
from pathlib import Path

# Dependencias, salidas de build y entornos: nunca contienen código ni datos del proyecto.
PODAR = {"node_modules", ".git", "dist", "build", ".venv-build", ".venv", "venv", "__pycache__", ".pytest_cache",
         ".ruff_cache", ".mypy_cache", "_to_delete", "release_evidence"}


def archivos(raiz: Path, patrones: Iterable[str], podar: Iterable[str] = ()) -> Iterator[Path]:
    """Archivos de `raiz` cuyo NOMBRE casa con algún patrón (fnmatch), sin entrar en las carpetas podadas."""
    patrones = tuple(patrones)
    excluir = PODAR | set(podar)
    for dirpath, dirs, nombres in os.walk(raiz):
        dirs[:] = [d for d in dirs if d not in excluir]
        for n in nombres:
            if any(fnmatch.fnmatch(n, p) for p in patrones):
                yield Path(dirpath) / n
