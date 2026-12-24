"""file_evidence.py — qué iba a pasar con un archivo y qué pasó de verdad.

Justo antes de tocar el disco, `Workspace` anuncia aquí el cambio: cómo está el archivo y cómo va a quedar. Si alguien escucha (el diario de
acciones, agent/effect_journal.py), lo anota. Tras un corte, `verdict` compara el archivo con las dos cosas y responde sin adivinar:

  done         está como iba a quedar
  not_started  está como antes: no se tocó
  conflict     no coincide con ninguna: alguien lo cambió después o quedó a medias

Solo se guardan rutas relativas y huellas, nunca contenido. Sin nadie escuchando no se calcula nada.
"""
from __future__ import annotations

import contextlib
import contextvars
import hashlib
import os
from collections.abc import Callable
from pathlib import Path

DONE, NOT_STARTED, CONFLICT = "done", "not_started", "conflict"
MAX_HASH_BYTES = 25 * 1024 * 1024          # por encima, tamaño y fecha: leer un vídeo entero para moverlo costaría segundos
_LISTENER: contextvars.ContextVar[Callable[[dict], None] | None] = contextvars.ContextVar("andromeda_file_evidence", default=None)


@contextlib.contextmanager
def listening(listener: Callable[[dict], None] | None):
    """Mientras dure, los cambios anunciados en este hilo llegan a `listener`. Si `listener` falla, el cambio no llega a hacerse."""
    token = _LISTENER.set(listener)
    try:
        yield
    finally:
        _LISTENER.reset(token)


def _sha(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return "sha:" + h.hexdigest()


def signature(p: Path) -> str | None:
    """Huella de lo que hay en `p` (None = nada). Un enlace no se sigue."""
    if p.is_symlink():
        return "link:" + hashlib.sha256(os.readlink(p).encode("utf-8", "surrogateescape")).hexdigest()
    try:
        st = p.stat()
    except FileNotFoundError:
        return None
    if p.is_dir():
        return f"dir:{st.st_ino}"
    return _sha(p) if st.st_size <= MAX_HASH_BYTES else f"stat:{st.st_size}:{st.st_mtime_ns}"


def _is(p: Path, expected: str | None) -> bool:
    if expected and expected.startswith("sha:") and p.is_file() and not p.is_symlink():
        return _sha(p) == expected                 # también si pesa más del tope: lo previsto se anotó por contenido
    return signature(p) == expected


def _tell(root: Path, op: str, **item) -> None:
    listener = _LISTENER.get()
    if listener is not None:
        listener({"op": op, "root": str(root), **item})


def _rel(root: Path, p: Path) -> str:
    return p.relative_to(root).as_posix()


def will_write(root: Path, p: Path, data: bytes) -> None:
    if _LISTENER.get() is not None:
        _tell(root, "write", path=_rel(root, p), before=signature(p), after="sha:" + hashlib.sha256(data).hexdigest())


def will_copy_dir(root: Path, dst: Path) -> None:
    if _LISTENER.get() is not None:
        _tell(root, "copy_dir", path=_rel(root, dst))


def will_move(root: Path, src: Path, dst: Path) -> None:
    if _LISTENER.get() is not None:
        _tell(root, "move", src=_rel(root, src), path=_rel(root, dst), moved=signature(src), before=signature(dst))


def will_delete(root: Path, p: Path, trash: Path | None = None) -> None:
    if _LISTENER.get() is not None:
        _tell(root, "delete", path=_rel(root, p), before=signature(p), trash=_rel(root, trash) if trash is not None else None)


def verdict(item: dict) -> str:
    """Compara el disco con lo anotado. Lo que no se puede leer cuenta como «no coincide»: nunca como hecho ni como no empezado."""
    try:
        root = Path(item["root"])
        if not root.is_dir():                                  # disco sin montar o carpeta movida: no se sabe nada
            return CONFLICT
        p, op = root / item["path"], item["op"]
        if op == "write":
            return DONE if _is(p, item["after"]) else NOT_STARTED if _is(p, item["before"]) else CONFLICT
        if op == "copy_dir":                                   # la copia se prepara aparte y aparece entera de una vez
            return NOT_STARTED if signature(p) is None else DONE if p.is_dir() else CONFLICT
        if op == "move":
            src = root / item["src"]
            if signature(src) is None:
                return DONE if _is(p, item["moved"]) else CONFLICT
            return NOT_STARTED if _is(src, item["moved"]) and _is(p, item["before"]) else CONFLICT
        if op == "delete":
            trashed = item.get("trash") and signature(root / item["trash"]) is not None
            if signature(p) is None:
                return DONE if trashed or not item.get("trash") else CONFLICT
            return NOT_STARTED if _is(p, item["before"]) and not trashed else CONFLICT
    except (OSError, KeyError, TypeError, ValueError):
        pass
    return CONFLICT


def overall(items: list[dict]) -> str:
    """Veredicto de una acción que solo cambia archivos. Sin ningún cambio anunciado, no llegó a tocar nada."""
    seen = {verdict(i) for i in items}
    return NOT_STARTED if not seen else seen.pop() if len(seen) == 1 else CONFLICT
