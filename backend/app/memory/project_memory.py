"""Memoria de proyecto: un archivo de texto (una línea por dato) dentro de la carpeta del proyecto.

La escribe el usuario en el panel del proyecto y también el agente (memory_write/edit/forget cuando el chat es de un proyecto);
solo se carga en las conversaciones de ese proyecto, nunca en las demás.
"""
from __future__ import annotations

import hashlib
import re
import threading

from app.memory.projects import ProjectError, project_root

# PMN-007: UNA sección crítica por proceso para leer→modificar→escribir (RLock: add/edit/forget reentran en write). La escritura
# es atómica (temporal + fsync + replace), así que un fallo a mitad conserva la versión anterior.
_lock = threading.RLock()
MAX_CHARS = 20_000


class ConflictError(ValueError):
    """La memoria cambió desde la revisión que el llamante leyó (CAS): hay que volver a leer antes de escribir."""


def _file(pid: str):
    root = project_root(pid, create=True)
    return root.parent / "memory.md"


def read(pid: str) -> str:
    try:
        return _file(pid).read_text(encoding="utf-8")
    except (OSError, ProjectError):
        return ""


def _rev_of(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()[:16]


def revision(pid: str) -> str:
    """Huella del contenido actual (sirve de revisión para el CAS)."""
    return _rev_of(read(pid))


def read_versioned(pid: str) -> tuple[str, str]:
    """(texto, revisión) coherentes entre sí."""
    with _lock:
        t = read(pid)
        return t, _rev_of(t)


def write_checked(pid: str, text: str, *, expected_rev: str | None = None) -> dict:
    """Escribe de forma atómica. `expected_rev` (opcional) = revisión leída: si ya no coincide → ConflictError y no se toca nada.
    Devuelve {text, rev, truncated, excess}: el exceso sobre MAX_CHARS se INFORMA (antes se perdía en silencio)."""
    bruto = (text or "").strip()
    texto = bruto[:MAX_CHARS]
    from app.platform_support.fsutil import atomic_write_text
    with _lock:
        if expected_rev is not None and expected_rev != _rev_of(read(pid)):
            raise ConflictError("la memoria del proyecto cambió mientras la editabas: vuelve a leerla")
        f = _file(pid)
        atomic_write_text(f, texto + ("\n" if texto else ""))
        rev = _rev_of(texto + ("\n" if texto else ""))
    return {"text": texto, "rev": rev, "truncated": len(bruto) > MAX_CHARS, "excess": max(0, len(bruto) - MAX_CHARS)}


def write(pid: str, text: str) -> str:
    """API histórica (panel del proyecto): devuelve el texto guardado. Sigue recortando a MAX_CHARS; quien necesite saberlo usa
    `write_checked`. Las herramientas del agente (add/edit) NO recortan: avisan."""
    return write_checked(pid, text)["text"]


def _guardar_sin_recorte(pid: str, lineas: list[str]) -> None:
    nuevo = "\n".join(lineas).strip()
    if len(nuevo) > MAX_CHARS:
        raise ValueError(f"la memoria del proyecto está llena ({len(nuevo)} > {MAX_CHARS} caracteres): olvida o resume datos antiguos "
                         "antes de añadir más; no se ha guardado nada")
    write_checked(pid, nuevo)


def purge(pid: str) -> bool:
    """AND-58: borra la memoria de proyecto (memory.md) al borrar el proyecto. No crea nada si no existía."""
    try:
        f = project_root(pid).parent / "memory.md"      # sin crear la carpeta
        with _lock:
            f.unlink()
        return True
    except (OSError, ProjectError):
        return False


def _norm(s: str) -> str:
    return re.sub(r"[^\w]+", " ", (s or "").lower()).strip()


def _lines(pid: str) -> list[str]:
    return [ln for ln in read(pid).splitlines() if ln.strip()]


def add(pid: str, line: str) -> str:
    line = " ".join(str(line or "").split())[:500]
    if len(line) < 4:
        raise ValueError("el dato es demasiado corto")
    with _lock:
        ls = _lines(pid)
        if any(_norm(x.lstrip("- ")) == _norm(line) for x in ls):
            return line
        _guardar_sin_recorte(pid, [*ls, f"- {line}"])
    return line


def _match(pid: str, old: str) -> tuple[list[str], list[int]]:
    ls, o = _lines(pid), _norm(old)
    if len(o) < 3:
        raise ValueError("indica qué dato (al menos unas palabras)")
    return ls, [i for i, x in enumerate(ls) if o in _norm(x)]


def edit(pid: str, old: str, new: str) -> tuple[str, str]:
    with _lock:
        ls, hits = _match(pid, old)
        if not hits:
            raise ValueError("no hay ningún dato del proyecto que contenga eso")
        if len(hits) > 1:
            raise ValueError("varios datos coinciden: " + " | ".join(ls[i][:70] for i in hits[:4]))
        new = " ".join(str(new or "").split())[:500]
        if len(new) < 4:
            raise ValueError("el texto nuevo es demasiado corto")
        antiguo = ls[hits[0]]
        ls[hits[0]] = f"- {new}"
        _guardar_sin_recorte(pid, ls)
    return antiguo, new


def forget(pid: str, old: str) -> list[str]:
    with _lock:
        ls, hits = _match(pid, old)
        if not hits:
            raise ValueError("no hay ningún dato del proyecto que contenga eso")
        quitados = [ls[i] for i in hits]
        _guardar_sin_recorte(pid, [x for i, x in enumerate(ls) if i not in hits])
    return quitados
