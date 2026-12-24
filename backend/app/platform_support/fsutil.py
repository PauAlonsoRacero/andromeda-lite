"""fsutil.py — Escritura segura de archivos pequeños de estado (CORE-04).

Garantías de `atomic_write_text` / `atomic_write_json`:
- Nunca deja el destino a medias: se escribe en un temporal ÚNICO de la misma carpeta (`mkstemp`), se vuelca a disco
  (`fsync`) y se renombra con `os.replace`, que es atómico en el mismo sistema de archivos. Si algo falla antes del
  renombrado, el destino conserva su contenido anterior y el temporal se borra.
- Dos escrituras simultáneas del mismo archivo no se pisan el temporal (antes todas usaban `<archivo>.tmp`): un candado
  por ruta las serializa dentro del proceso.
- Permisos 0600 por defecto (son datos del usuario: preferencias, claves, sesiones). `mode=` para otro valor.
- `locked(path)` sirve para leer-modificar-escribir sin perder la actualización de otro hilo.
"""
from __future__ import annotations

import contextlib
import json
import os
import sys
import tempfile
import threading
import weakref
from pathlib import Path
from typing import Any

_locks: "weakref.WeakValueDictionary[str, threading.RLock]" = weakref.WeakValueDictionary()   # DBG-042: sin referencias vivas se libera
_locks_guard = threading.Lock()


def _lock_for(path: Path) -> threading.RLock:
    k = os.path.abspath(str(path))
    with _locks_guard:
        lk = _locks.get(k)
        if lk is None:
            lk = _locks[k] = threading.RLock()
        return lk


@contextlib.contextmanager
def locked(path: str | Path):
    """Candado de proceso para una ruta: úsalo alrededor de leer → modificar → `atomic_write_*`."""
    lk = _lock_for(Path(path))
    with lk:
        yield


def _fsync_dir(d: Path) -> None:
    if os.name == "nt":                              # Windows no permite abrir carpetas para fsync
        return
    try:
        fd = os.open(str(d), os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def atomic_write_bytes(path: str | Path, data: bytes, *, mode: int | None = 0o600) -> None:
    destino = Path(path)
    destino.parent.mkdir(parents=True, exist_ok=True)
    with _lock_for(destino):
        fd, tmp = tempfile.mkstemp(dir=str(destino.parent), prefix=f".{destino.name}.", suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            if mode is not None and os.name != "nt":     # en Windows mandan las ACL de la carpeta del usuario
                os.chmod(tmp, mode)
            os.replace(tmp, destino)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(tmp)
            raise
        _fsync_dir(destino.parent)


def atomic_write_text(path: str | Path, text: str, encoding: str = "utf-8", *, mode: int | None = 0o600) -> None:
    """Escribe texto de forma atómica (ver el docstring del módulo)."""
    atomic_write_bytes(path, text.encode(encoding), mode=mode)


def atomic_write_json(path: str | Path, obj: Any, *, mode: int | None = 0o600, **dump_kw: Any) -> None:
    """`json.dumps(obj, **dump_kw)` + escritura atómica. Serializa ANTES de tocar el disco: si el objeto no se puede
    convertir a JSON, el archivo no se toca."""
    atomic_write_text(path, json.dumps(obj, **dump_kw), mode=mode)


def read_json_or(path: str | Path, default: Any) -> Any:
    """PERF-ARCH (calidad): lee JSON; si falta, `default`. Si está CORRUPTO, lo aparta como `<nombre>.corrupt-<epoch>` (no se pierde)
    y avisa en el log antes de devolver `default`. Antes los almacenes devolvían el valor vacío con `except Exception` y el
    siguiente guardado SOBRESCRIBÍA el archivo dañado: pérdida silenciosa de datos."""
    import logging
    import time
    p = Path(path)
    try:
        raw = p.read_text(encoding="utf-8")
    except FileNotFoundError:
        return default
    except OSError as exc:
        logging.getLogger("andromeda.fsutil").warning("no se pudo leer %s: %s", p.name, exc)
        return default
    try:
        return json.loads(raw)
    except ValueError:
        destino = p.with_name(f"{p.name}.corrupt-{int(time.time())}")
        with contextlib.suppress(OSError):
            os.replace(p, destino)
        logging.getLogger("andromeda.fsutil").warning("%s estaba dañado: apartado como %s", p.name, destino.name)
        return default


def rmtree(path: str | Path, *, ignore_errors: bool = False) -> None:
    """`shutil.rmtree` que también borra los archivos de solo lectura: en Windows no se pueden borrar y git deja así sus objetos."""
    import shutil
    import stat

    def quitar(fn, p, _exc):
        try:
            os.chmod(p, stat.S_IWRITE)
            fn(p)
        except OSError:
            if not ignore_errors:
                raise
    if os.name == "nt":
        shutil.rmtree(path, **{"onexc" if sys.version_info >= (3, 12) else "onerror": quitar})
    else:
        shutil.rmtree(path, ignore_errors=ignore_errors)
