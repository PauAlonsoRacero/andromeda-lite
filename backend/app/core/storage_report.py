"""storage_report.py — qué ocupa Andromeda en el disco, por categorías, y acciones de limpieza acotadas.

Solo se lee tamaño y nombre de lo que hay en la carpeta de datos y en el workspace; nunca contenido. No se sigue ningún enlace simbólico
(no puede sacar al recuento fuera de esas carpetas). Las acciones que borran están limitadas a nombres conocidos dentro de esas
carpetas: copias `andromeda-*.zip` y la papelera interna del workspace.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

_MAX_FILES = 200_000
_COPIA = re.compile(r"^andromeda-[\w.-]+\.zip$")

# nombre de archivo/carpeta de primer nivel → categoría. Lo que no esté aquí cuenta como «otros».
_CATS = {
    "chats.db": "conversations", "chats.db-wal": "conversations", "chats.db-shm": "conversations",
    "memory.db": "memory", "memory.db-wal": "memory", "memory.db-shm": "memory", "memory.db.bak": "memory", "memory_cold": "memory",
    "traces.db": "traces", "traces.db-wal": "traces", "traces.db-shm": "traces",
    "training_corpus.db": "training", "training_corpus.db-wal": "training", "training_corpus.db-shm": "training",
    "schedules.db": "settings", "schedules.db-wal": "settings", "schedules.db-shm": "settings",
    "ui_state.json": "settings", "search_settings.json": "settings",
    "versions": "versions", "backups": "backups",
}


def tree_size(path: Path, limit: int = _MAX_FILES) -> tuple[int, int, bool]:
    """(bytes, nº de archivos, truncado) sin seguir enlaces simbólicos."""
    total = files = 0
    stack = [str(path)]
    while stack:
        d = stack.pop()
        try:
            with os.scandir(d) as it:
                for e in it:
                    try:
                        if e.is_symlink():
                            continue
                        if e.is_dir(follow_symlinks=False):
                            stack.append(e.path)
                        elif e.is_file(follow_symlinks=False):
                            total += e.stat(follow_symlinks=False).st_size
                            files += 1
                            if files >= limit:
                                return total, files, True
                    except OSError:
                        continue
        except OSError:
            continue
    return total, files, False


def data_report(base: Path) -> dict:
    cats: dict[str, int] = {}
    truncated = False
    try:
        entries = list(os.scandir(base))
    except OSError:
        entries = []
    for e in entries:
        try:
            if e.is_symlink():
                continue
            cat = _CATS.get(e.name, "other")
            if e.is_dir(follow_symlinks=False):
                size, _, tr = tree_size(Path(e.path))
                truncated |= tr
            else:
                size = e.stat(follow_symlinks=False).st_size
        except OSError:
            continue
        cats[cat] = cats.get(cat, 0) + size
    return {"categories": cats, "truncated": truncated}


def workspace_report(root: Path) -> dict:
    total, files, trunc = tree_size(root)
    trash = root / ".andromeda_trash"
    t_size, t_files, _ = tree_size(trash) if trash.is_dir() else (0, 0, False)
    return {"bytes": max(0, total - t_size), "files": max(0, files - t_files), "trash_bytes": t_size, "trash_files": t_files, "truncated": trunc}


def disk_report(path: Path) -> dict | None:
    try:
        du = shutil.disk_usage(path if path.exists() else path.parent)
    except OSError:
        return None
    return {"free": du.free, "total": du.total, "used": du.used}


def prune_backups(backups: Path, keep: int = 5, keep_pre: int = 2) -> dict:
    """Borra copias antiguas: conserva las `keep` más recientes y las `keep_pre` últimas de «antes de restaurar»."""
    keep, keep_pre = max(1, int(keep)), max(1, int(keep_pre))
    files = [f for f in backups.glob("andromeda-*.zip") if _COPIA.match(f.name) and f.is_file() and not f.is_symlink()]
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    pre = [f for f in files if "pre-restauracion" in f.name]
    norm = [f for f in files if "pre-restauracion" not in f.name]
    doomed = norm[keep:] + pre[keep_pre:]
    freed = 0
    for f in doomed:
        try:
            freed += f.stat().st_size
            f.unlink()
        except OSError:
            pass
    return {"removed": len(doomed), "bytes_freed": freed}


def purge_trash(root: Path, days: int, *, now: float | None = None) -> dict:
    """DBG-036: borra de la papelera lo que lleva más de `days` días. La fecha sale del prefijo de milisegundos del nombre
    (`<ms>.v2__ruta` o `<ms>__ruta`); un nombre sin fecha legible NO se toca. Con days=0 no se borra nada (0 = sin límite)."""
    trash = root / ".andromeda_trash"
    if int(days) <= 0 or not trash.is_dir() or trash.is_symlink():
        return {"removed": 0, "bytes_freed": 0}
    limite = ((now if now is not None else time.time()) - int(days) * 86400) * 1000
    removed = freed = 0
    for child in trash.iterdir():
        m = re.match(r"^(\d{10,})(?:\.v2)?__", child.name)
        if not m or int(m.group(1)) >= limite:
            continue
        try:
            size = tree_size(child)[0] if child.is_dir() and not child.is_symlink() else child.lstat().st_size
            if child.is_dir() and not child.is_symlink():
                shutil.rmtree(child)
            else:
                child.unlink()
            removed += 1
            freed += size
        except OSError:
            pass
    return {"removed": removed, "bytes_freed": freed}


def empty_trash(root: Path) -> dict:
    trash = root / ".andromeda_trash"
    if not trash.is_dir() or trash.is_symlink():
        return {"removed": 0, "bytes_freed": 0}
    size, n, _ = tree_size(trash)
    for child in trash.iterdir():
        try:
            if child.is_dir() and not child.is_symlink():
                shutil.rmtree(child)
            else:
                child.unlink()
        except OSError:
            pass
    return {"removed": n, "bytes_freed": size}


def open_in_file_manager(path: Path) -> bool:
    """Abre una carpeta (ya validada por quien llama) con el explorador del sistema. Sin shell."""
    from app.platform_support.env import DESKTOP, build_child_env
    try:
        if sys.platform.startswith("win"):
            os.startfile(str(path))                      # type: ignore[attr-defined]  # noqa: S606
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(path)], env=build_child_env("abrir-carpeta"))         # noqa: S603,S607
        else:
            subprocess.Popen(["xdg-open", str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             env=build_child_env("abrir-carpeta", DESKTOP))  # noqa: S603,S607
        return True
    except Exception:                                    # noqa: BLE001
        return False
