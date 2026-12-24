"""locking.py — ART2-005: bloqueo por artefacto compartido entre instancias, hilos y procesos.

`tools.store()` crea un `ArtifactStore` por llamada, así que un `RLock` de instancia no serializa nada: dos escritores leían la misma
revisión y uno pisaba al otro (reproducido en tests/test_art2_concurrencia.py). Este módulo da:
  · un `RLock` de PROCESO por artefacto (clave: carpeta del almacén + id), reentrante por hilo;
  · un bloqueo de FICHERO (`<almacén>/_locks/<id>.lock`: fuera de la carpeta del artefacto, para poder moverla a la papelera o borrarla
    con el bloqueo tomado) entre procesos (CLI, otra instancia de la app): `fcntl.flock` en POSIX, `msvcrt.locking` en Windows.
Reentrante: el hilo que ya lo tiene vuelve a entrar sin bloquearse. Espera acotada: pasado el plazo lanza `LockTimeout`."""
from __future__ import annotations

import contextlib
import os
import threading
import time
from pathlib import Path

DEFAULT_TIMEOUT = 30.0
LOCK_DIR = "_locks"


class LockTimeout(TimeoutError):
    pass


class _Entry:
    __slots__ = ("rlock", "depth", "fd")

    def __init__(self) -> None:
        self.rlock = threading.RLock()
        self.depth = 0
        self.fd: int | None = None


_REG: dict[str, _Entry] = {}
_REG_LOCK = threading.Lock()


def _entry(key: str) -> _Entry:
    with _REG_LOCK:
        e = _REG.get(key)
        if e is None:
            e = _REG[key] = _Entry()
        return e


def _try_flock(fd: int) -> bool:
    try:
        if os.name == "nt":                                    # pragma: no cover  (Windows)
            import msvcrt
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _unflock(fd: int) -> None:
    with contextlib.suppress(OSError):
        if os.name == "nt":                                    # pragma: no cover
            import msvcrt
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_UN)


def lock_path(base: Path, name: str) -> Path:
    return Path(base) / LOCK_DIR / f"{name}.lock"


@contextlib.contextmanager
def artifact_lock(base: Path | str, name: str, timeout: float = DEFAULT_TIMEOUT):
    """Sección crítica sobre `name` (id de artefacto, o «_papelera» / «_index» para operaciones globales)."""
    base = Path(base)
    key = f"{os.path.abspath(base)}::{name}"
    e = _entry(key)
    deadline = time.monotonic() + timeout
    if not e.rlock.acquire(timeout=max(0.0, timeout)):
        raise LockTimeout(f"el artefacto {name} está ocupado")
    try:
        if e.depth == 0:
            p = lock_path(base, name)
            p.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(str(p), os.O_RDWR | os.O_CREAT, 0o600)
            try:
                while not _try_flock(fd):
                    if time.monotonic() >= deadline:
                        raise LockTimeout(f"el artefacto {name} está ocupado por otro proceso")
                    time.sleep(0.005)
            except BaseException:
                os.close(fd)
                raise
            e.fd = fd
        e.depth += 1
        try:
            yield
        finally:
            e.depth -= 1
            if e.depth == 0 and e.fd is not None:
                _unflock(e.fd)
                with contextlib.suppress(OSError):
                    os.close(e.fd)
                e.fd = None
    finally:
        e.rlock.release()


def forget(base: Path | str, name: str) -> None:
    """Quita el fichero de bloqueo de un artefacto purgado (best-effort; el registro en memoria es un objeto pequeño)."""
    with contextlib.suppress(OSError):
        lock_path(Path(base), name).unlink()
