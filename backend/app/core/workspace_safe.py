"""Primitivas de seguridad del workspace (extraídas de `workspace.py` por presupuesto de tamaño; mismas funciones y comportamiento):
nombres reservados de Windows, apertura sin seguir enlaces (TOCTOU) y ruta real de un descriptor."""
from __future__ import annotations

import os
import re
from pathlib import Path


def _err():
    from app.core.workspace import WorkspaceError           # perezoso: workspace.py importa este módulo
    return WorkspaceError


_WIN_RESERVED = re.compile(r"^(con|prn|aux|nul|com[1-9]|lpt[1-9])(\..*)?$", re.IGNORECASE)


def windows_name_problem(seg: str) -> str | None:
    """Fase 21.7: nombres que Windows trata de forma especial (dispositivos, punto/espacio final, flujos alternativos `a.txt:x`).
    Pura y probada en cualquier sistema; solo se aplica en Windows (en otros sistemas `con.txt` es un nombre normal)."""
    if _WIN_RESERVED.match(seg):
        return "nombre reservado de Windows"
    if seg != seg.rstrip(" .") and seg not in (".", ".."):
        return "Windows no admite nombres que terminen en punto o espacio"
    if ":" in seg:
        return "Windows no admite ':' en un nombre (flujos alternativos de datos)"
    if (m := re.search(r'[<>"|?*\x00-\x1f]', seg)):                 # AUD-FILES-12: antes llegaba a open() como OSError críptico
        return f"Windows no admite el carácter {m.group(0)!r} en un nombre de archivo"
    return None


def nombre_nuevo_problem(seg: str) -> str | None:
    """Ola 6 (4-dic): nombres de dispositivo de Windows (CON, PRN, AUX, NUL, COM1-9, LPT1-9, con o sin extensión) y nombres con punto o
    espacio final. A diferencia de `windows_name_problem` (solo se aplica en Windows), esto se aplica en TODOS los sistemas al CREAR un
    archivo o carpeta: un proyecto con `aux.txt` no se puede sincronizar, comprimir ni abrir en Windows. Nunca renombra en silencio:
    se rechaza con un motivo y el modelo/usuario elige otro nombre."""
    if seg in ("", ".", ".."):
        return None
    base = seg.split(".", 1)[0].rstrip(" ")                  # «con .txt» y «aux.» también son el dispositivo en Windows
    if _WIN_RESERVED.match(base) or _WIN_RESERVED.match(seg.rstrip(" .")):
        return "nombre reservado de Windows (CON, PRN, AUX, NUL, COM1-9, LPT1-9)"
    if seg != seg.rstrip(" ."):
        return "los nombres no pueden terminar en punto o espacio (Windows los trunca)"
    return None


def safe_open_dir_nofollow(path: Path, root: Path | None = None) -> int:
    """TOCTOU (4-dic): abre `path` (directorio) con O_NOFOLLOW|O_DIRECTORY y, si se da `root`, comprueba por el descriptor que sigue dentro
    de ella (en Linux/macOS se compara el realpath del propio fd). Devuelve el fd (el llamador lo cierra)."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_DIRECTORY", 0)
    try:
        fd = os.open(str(path), flags)
    except OSError as exc:
        raise _err()(f"no se puede abrir la carpeta de forma segura: {exc.strerror or exc}") from exc
    try:
        if root is not None:
            real = _fd_realpath(fd)
            r = os.path.realpath(str(root))
            if real is not None and real != r and not real.startswith(r.rstrip(os.sep) + os.sep):
                raise _err()("ruta fuera del workspace (la carpeta cambió durante la operación)")
        return fd
    except BaseException:
        os.close(fd)
        raise


def _fd_realpath(fd: int) -> str | None:
    """Ruta real de un descriptor abierto (Linux: /proc/self/fd; macOS: F_GETPATH). None si el sistema no lo permite (Windows)."""
    try:
        if os.path.isdir("/proc/self/fd"):
            return os.path.realpath(os.readlink(f"/proc/self/fd/{fd}"))
        import fcntl
        if hasattr(fcntl, "F_GETPATH"):
            return os.path.realpath(fcntl.fcntl(fd, fcntl.F_GETPATH, b"\0" * 1024).split(b"\0", 1)[0].decode())
    except (OSError, ImportError, ValueError):
        pass
    return None


def _open_rb(p: Path):
    """V2-SEC-02: abre para lectura SIN seguir un enlace en el último componente (O_NOFOLLOW) y comprueba por descriptor que es un
    archivo regular. `resolve()` seguido de `open()` solo dejaba una ventana (TOCTOU): si entre medias el archivo pasa a ser un
    symlink, la apertura falla en vez de leer fuera. No cubre directorios intermedios intercambiados (límite conocido)."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(str(p), flags)
    except OSError as exc:
        raise _err()(f"no se puede abrir el archivo de forma segura: {exc.strerror or exc}") from exc
    try:
        import stat as _stat
        if not _stat.S_ISREG(os.fstat(fd).st_mode):
            raise _err()("no es un archivo regular")
        return os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise


def trash_name(rel: str, stamp: int) -> str:
    """Nombre en la papelera: ruta relativa completa + hora en un nombre plano. N42-005: codificación INYECTIVA y versionada («.v2»):
    '%'→'%25', '~'→'%7E' y solo después '/'→'~'. Así `a~b.txt` y `a/b.txt` no comparten nombre."""
    return f"{stamp}.v2__" + rel.replace("%", "%25").replace("~", "%7E").replace("/", "~")


def trash_original(trash_id: str, dest: str | None = None) -> str:
    """Ruta que tenía un elemento de la papelera (la inversa de `trash_name`)."""
    head, _, encoded = trash_id.partition("__") if "__" in trash_id else ("", "", trash_id)
    if head.endswith(".v2"):
        if re.search(r"%(?!25|7E)", encoded):
            raise _err()("el nombre guardado en la papelera está dañado: indica un destino")
        return encoded.replace("~", "/").replace("%7E", "~").replace("%25", "%")
    if "~" in encoded and not dest:
        # Formato antiguo: '~' valía por '/' y por un '~' literal. No se adivina: se pide el destino.
        raise _err()("entrada antigua de la papelera con nombre ambiguo ('~'): indica el destino al restaurar")
    return encoded.replace("~", "/")
