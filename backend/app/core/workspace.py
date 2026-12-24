"""
Andromeda Workspace — acceso seguro al sistema de archivos.

Permite que Andromeda cree, lea, modifique y borre archivos en local, como
hace Claude, PERO con un perímetro de seguridad estricto:

  • Todas las operaciones quedan confinadas a un directorio raíz (workspace).
  • Imposible escapar del workspace con "..", rutas absolutas o symlinks.
  • El borrado es reversible por defecto (mueve a una papelera interna).
  • Cada operación se valida antes de tocar el disco.

El workspace por defecto es ~/Andromeda_Files, pero se puede cambiar con la
variable de entorno ANDROMEDA_WORKSPACE (p. ej. apuntar a ~/Documents).

Como Andromeda es local-first, el usuario opera sobre SUS propios archivos en
SU máquina; el perímetro existe para que un error del modelo (o un prompt
malicioso inyectado vía web) no pueda tocar nada fuera del workspace elegido.
"""

from __future__ import annotations

from app.platform_support import paths as _paths
from app.platform_support import text_encoding as _te
import contextlib
import logging
import os
import re
import shutil
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path


logger = logging.getLogger(__name__)


class WorkspaceError(Exception):
    """Error de operación de workspace (ruta inválida, fuera de límites, etc)."""


# Límites defensivos
class WorkspaceEncodingError(WorkspaceError):
    """30-nov: el texto nuevo no cabe en la codificación del archivo (Windows-1252/Latin-1). Lleva `encoding` y `chars`."""

    def __init__(self, exc: "_te.EncodingMismatch"):
        super().__init__(str(exc))
        self.encoding, self.chars = exc.encoding, exc.chars


_MAX_FILE_BYTES = 25 * 1024 * 1024      # 25 MB por archivo
_MAX_LIST_ENTRIES = 5000                # techo al listar
_TRASH_DIRNAME = ".andromeda_trash"     # papelera interna (oculta)
_HISTORY_DIRNAME = ".andromeda_history"  # versiones previas al sobrescribir (oculta)
_RESERVED_DIRS = (_TRASH_DIRNAME, _HISTORY_DIRNAME)
_LIST_IGNORED = {"node_modules", ".git", "__pycache__", ".andromeda-worktrees"}   # F14: ruido que no es del usuario
_MAX_COPY_ENTRIES = 20000               # N3-026: tope de entradas al copiar una carpeta
_MAX_COPY_BYTES = 512 * 1024 * 1024     # N3-026: tope de bytes del ÁRBOL (la cuota por archivo no basta)
_MAX_COPY_DEPTH = 40                    # N3-026: profundidad máxima
_CTX_TTL_S = 2.0                        # DBG-049: vida de la caché del bloque de contexto (cambios externos se ven en ≤ 2 s)
_CTX_MAX = 32
_CTX_CACHE: dict[tuple, tuple[float, str, bool]] = {}   # (raíz, max_files, inline) → (instante, texto, ¿incluyó un secreto?)


def _ctx_invalidar(root) -> None:
    r = str(root)
    for k in [k for k in _CTX_CACHE if k[0] == r]:
        _CTX_CACHE.pop(k, None)


def _muta(fn):
    """Decorador: toda operación que modifica el árbol invalida la caché del contexto de esa raíz."""
    import functools

    @functools.wraps(fn)
    def _w(self, *a, **k):
        try:
            return fn(self, *a, **k)
        finally:
            _ctx_invalidar(self.root)
    return _w


def _default_workspace() -> Path:
    """Carpeta de trabajo por defecto, en un sitio VISIBLE para el usuario.

    Preferimos ~/Desktop/Andromeda (o ~/Escritorio/Andromeda en sistemas en
    español) para que los archivos que crea la IA aparezcan donde el usuario
    los ve, no en una carpeta escondida. Si no hay Escritorio, caemos a
    ~/Andromeda_Files.
    """
    home = Path.home()
    for desktop_name in ("Desktop", "Escritorio"):
        desktop = home / desktop_name
        if desktop.is_dir():
            return desktop / "Andromeda"
    return home / "Andromeda_Files"


def _pref_file() -> Path:
    return _paths.data_dir() / "workspace.json"


_WIN_SYSTEM_TOP = frozenset({"windows", "program files", "program files (x86)", "programdata", "$recycle.bin", "system volume information",
                             "recovery", "boot", "perflogs"})


def _choice_problem_windows(path: str, home: str) -> str | None:
    """DBG-033: reglas de carpeta de trabajo en Windows (rutas `PureWindowsPath`, sin tocar el disco). Dentro de tu carpeta personal
    se aplican las mismas reglas que en POSIX; fuera, vale cualquier carpeta de una unidad (D:\\Proyectos) salvo la raíz de la unidad
    y las carpetas del sistema (Windows, Program Files…) o de otros usuarios (Users)."""
    from pathlib import PureWindowsPath
    p, h = PureWindowsPath(path), PureWindowsPath(home)
    if not p.drive or not p.root:
        return "indica una ruta absoluta con unidad (p. ej. D:\\Proyectos)"
    pl = [x.lower() for x in p.parts[1:]]
    hl = [x.lower() for x in h.parts[1:]]
    if p.drive.lower() == h.drive.lower() and pl[:len(hl)] == hl:
        rel = p.parts[1 + len(hl):]
        if not rel:
            return "elige una carpeta DENTRO de tu carpeta personal (no la carpeta personal entera)"
        if any(seg.startswith(".") for seg in rel) or rel[0].lower() == "appdata":
            return "esa carpeta es oculta o del sistema"
        return None
    if not pl:
        return "elige una carpeta dentro de la unidad, no la unidad entera"
    if pl[0] in _WIN_SYSTEM_TOP or (pl[0] == "users" and p.drive.lower() == h.drive.lower()):
        return "esa carpeta es del sistema o de otro usuario"
    if any(seg.startswith(".") for seg in pl):
        return "esa carpeta es oculta o del sistema"
    return None


def workspace_choice_problem(path: str) -> str | None:
    """¿Se puede usar esta carpeta como carpeta de trabajo? None si sí; si no, el motivo. Solo dentro de tu carpeta personal (o discos
    externos), nunca la carpeta personal entera, carpetas ocultas ni del sistema."""
    p = Path(str(path or "").strip()).expanduser()
    if not str(path or "").strip() or not p.is_absolute():
        return "indica una ruta absoluta (p. ej. /Users/tu-nombre/Downloads)"
    try:
        r = p.resolve()
    except (OSError, ValueError):
        return "la ruta no es válida"
    home = Path.home().resolve()
    if os.name == "nt":
        if not r.is_dir():
            return "esa carpeta no existe"
        return _choice_problem_windows(str(r), str(home))
    ext = str(r).startswith(("/Volumes/", "/media/", "/mnt/"))
    if not r.is_dir():
        return "esa carpeta no existe"
    if r == home or (home not in r.parents and not ext):
        return "elige una carpeta DENTRO de tu carpeta personal (no la carpeta personal entera)"
    rel = r.relative_to(home).parts if home in r.parents else r.parts[3:]
    if any(seg.startswith(".") for seg in rel) or (rel and rel[0] in ("Library", "Applications", "AppData")):
        return "esa carpeta es oculta o del sistema"
    return None


def set_workspace_choice(path: str) -> Path:
    """Guarda la carpeta de trabajo elegida por el usuario (la que usa el agente en el chat normal)."""
    problema = workspace_choice_problem(path)
    if problema:
        raise WorkspaceError(problema)
    import json as _json
    f = _pref_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    root = Path(str(path).strip()).expanduser().resolve()
    from app.platform_support.fsutil import atomic_write_json            # DBG-032: escritura atómica (nunca un JSON a medias)
    atomic_write_json(f, {"root": str(root)})
    return root


_SYNC_MARCAS = (("icloud", ("mobile documents", "com~apple~clouddocs")), ("onedrive", ("onedrive",)), ("dropbox", ("dropbox",)),
                ("google-drive", ("google drive", "googledrive", "my drive")), ("box", ("box sync",)), ("nextcloud", ("nextcloud",)))


def sync_provider(path) -> str | None:
    """DBG-034: ¿la carpeta cuelga de un directorio sincronizado en la nube? Detección por nombre de ruta (mejor esfuerzo; el Escritorio
    de iCloud/OneDrive no se distingue por la ruta). Devuelve el proveedor o None."""
    partes = [x.lower() for x in str(path).replace("\\", "/").split("/") if x]
    for prov, claves in _SYNC_MARCAS:
        if any(k in seg for seg in partes for k in claves):
            return prov
    return None


def clear_workspace_choice() -> None:
    try:
        _pref_file().unlink()
    except OSError:
        pass


def _chosen_workspace() -> Path | None:
    try:
        import json as _json
        raiz = _json.loads(_pref_file().read_text(encoding="utf-8")).get("root")
    except (OSError, ValueError, AttributeError):
        return None
    return Path(raiz) if raiz and workspace_choice_problem(raiz) is None else None


def get_workspace_root() -> Path:
    """Directorio raíz del workspace: variable ANDROMEDA_WORKSPACE > la que eligió el usuario en Ajustes > ~/Desktop/Andromeda."""
    env = os.getenv("ANDROMEDA_WORKSPACE")
    root = Path(env).expanduser() if env else (_chosen_workspace() or _default_workspace())
    root.mkdir(parents=True, exist_ok=True)
    return root.resolve()


from app.core.workspace_safe import _WIN_RESERVED, _fd_realpath, _open_rb, nombre_nuevo_problem, safe_open_dir_nofollow, windows_name_problem  # noqa: E402,F401


def _resolve_inside(root: Path, rel_path: str) -> Path:
    """
    Resuelve `rel_path` dentro de `root` y garantiza que NO escapa.

    Lanza WorkspaceError si la ruta intenta salirse (vía "..", ruta absoluta,
    o symlink que apunte fuera). Esta es la única puerta por la que pasan
    todas las operaciones, así que la seguridad vive aquí.
    """
    if rel_path is None:
        raise WorkspaceError("ruta vacía")

    raw = str(rel_path).strip().replace("\\", "/")

    # Una ruta absoluta que cae DENTRO de la carpeta de trabajo es válida (el modelo suele copiar la ruta que le dimos): se hace relativa.
    if raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
        try:
            _r = Path(root).resolve()
            _p = Path(raw).expanduser().resolve()
            if _p != _r and _r in _p.parents:
                raw = _p.relative_to(_r).as_posix()
        except (OSError, ValueError):
            pass
    # Rechazar el resto de rutas absolutas ANTES de normalizar (Unix "/x" y Windows "C:/x")
    if raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
        raise WorkspaceError(f"esa ruta está FUERA de la carpeta de trabajo ({Path(root).resolve()}): solo puedo crear y leer archivos ahí. "
                             "Usa una ruta relativa al proyecto (p. ej. index.html) o pídele al usuario que cambie la carpeta de trabajo en Ajustes → Almacenamiento.")

    # Rechazar cualquier componente ".." de forma explícita (defensa en capas)
    parts = [seg for seg in raw.split("/") if seg not in ("", ".")]
    if any(seg == ".." for seg in parts):
        raise WorkspaceError("ruta con '..' no permitida: no se puede salir del proyecto; usa una ruta relativa como docs/notas.md")

    if os.name == "nt":
        for seg in parts:
            if (problema := windows_name_problem(seg)):
                raise WorkspaceError(f"nombre no válido en Windows ({seg}): {problema}")

    cleaned = "/".join(parts)
    if not cleaned:
        raise WorkspaceError("ruta vacía o raíz no permitida: indica un archivo o carpeta del proyecto, p. ej. docs/notas.md")

    # La raíz también se resuelve: en macOS /var→/private/var y /tmp→/private/tmp, y con carpetas con alias,
    # iCloud o discos externos una raíz sin resolver hacía fallar TODA operación («ruta fuera del workspace»).
    if "\x00" in cleaned:                                    # DBG-030: byte nulo → 400 (WorkspaceError), no ValueError/500
        raise WorkspaceError("ruta no válida (carácter nulo)")
    try:
        root = Path(root).resolve()
        candidate = (root / cleaned).resolve()
    except (OSError, ValueError, RuntimeError) as exc:
        raise WorkspaceError(f"ruta no válida: {type(exc).__name__}") from exc

    # El candidato resuelto debe estar dentro de root (cubre symlinks, etc.)
    if candidate != root and root not in candidate.parents:
        raise WorkspaceError("ruta fuera del workspace")

    # SEC-04: defensa final con la lista única de rutas sensibles (por si la raíz contiene la carpeta personal).
    from app.security.sensitive_paths import is_sensitive
    # Como en Seatbelt: si la raíz YA vive dentro de una zona sensible (los proyectos están en ~/.andromeda/projects/…),
    # trabajar dentro de ella es lo normal y no se niega; lo que se niega es entrar desde fuera.
    if is_sensitive(candidate, home=Path.home()) and not is_sensitive(root, home=Path.home()):
        raise WorkspaceError("esa ruta guarda credenciales o datos privados (p. ej. ~/.ssh): no se puede leer ni modificar desde aquí")

    # Nunca dejar tocar la papelera ni el historial internos directamente
    for reservado in _RESERVED_DIRS:
        d = (root / reservado).resolve()
        if candidate == d or d in candidate.parents:
            raise WorkspaceError("ruta reservada")
    # V2-SEC-02: en macOS/Windows el sistema de archivos no distingue mayúsculas ni normalización Unicode: `.ANDROMEDA_TRASH/x`
    # llegaría a la papelera por otro nombre. Se compara el primer componente plegado (NFC + casefold).
    import unicodedata
    _rel0 = candidate.relative_to(root).parts[:1]
    if _rel0 and unicodedata.normalize("NFC", _rel0[0]).casefold() in {r.casefold() for r in _RESERVED_DIRS}:
        raise WorkspaceError("ruta reservada")

    return candidate


@dataclass
class FileInfo:
    path: str
    is_dir: bool
    size: int = 0
    modified: float = 0.0

    def to_dict(self) -> dict:
        return {
            "path": self.path,
            "is_dir": self.is_dir,
            "size": self.size,
            "modified": self.modified,
        }


@dataclass
class Workspace:
    """Fachada de operaciones de archivos confinadas a un directorio raíz."""

    root: Path = field(default_factory=get_workspace_root)
    # §4.26: almacén de versiones. None → el de la carpeta de datos; False → sin historial.
    versions: object = None
    checkpoint: int | None = None      # punto de control del turno (herramientas del agente)

    def __post_init__(self):
        # Aceptar tanto str como Path: normalizamos siempre a Path para que las
        # operaciones con '/' funcionen aunque se construya con una cadena.
        if not isinstance(self.root, Path):
            self.root = Path(self.root)
        self.root = self.root.resolve()          # ver _resolve_inside: raíces con enlaces simbólicos (macOS)
        if self.versions is None:
            from app.data.version_store import store_for
            self.versions = store_for(self.root)
        elif self.versions is False:
            self.versions = None

    def _nombre_nuevo_ok(self, p: Path) -> None:
        """Ola 6: rechaza, en cualquier SO, crear componentes con nombre reservado de Windows o punto/espacio final (solo los que no existen aún)."""
        try:
            partes = p.relative_to(self.root).parts
        except ValueError:
            return
        actual = self.root
        for seg in partes:
            actual = actual / seg
            if actual.exists() or actual.is_symlink():
                continue
            if (problema := nombre_nuevo_problem(seg)):
                raise WorkspaceError(f"nombre no válido ({seg}): {problema}")

    def _rel(self, p: Path) -> str:
        return str(p.relative_to(self.root)).replace("\\", "/")

    def _cp(self, label: str) -> int:
        """Punto de control del turno si lo hay; si no, uno propio por operación."""
        if self.checkpoint is not None:
            return self.checkpoint
        return self.versions.begin("manual", label, label)

    # ── lectura ──────────────────────────────────────────────────────────────
    def list(self, subpath: str = "") -> list[FileInfo]:
        """Lista archivos y carpetas (recursivo) bajo subpath."""
        # «.», «./» o vacío = la raíz del proyecto (los modelos suelen pedir así la carpeta actual); «/» y «C:» siguen rechazadas.
        sp = (subpath or "").strip().replace("\\", "/")
        if sp and not sp.startswith("/") and not re.match(r"^[A-Za-z]:", sp) and all(seg in ("", ".") for seg in sp.split("/")):
            sp = ""
        base = self.root if not sp else _resolve_inside(self.root, sp)
        if not base.exists():
            raise WorkspaceError(f"no existe: {subpath}")

        # F1: recorrido propio con poda (no entra en node_modules, .git, papelera…), sin seguir enlaces
        # a carpetas y con tope. El orden es el mismo que daba sorted(rglob("*")) (por partes de la ruta).
        if any(x in _RESERVED_DIRS or x in _LIST_IGNORED for x in base.relative_to(self.root).parts):
            return []
        out: list[FileInfo] = []
        pila = [base]
        pendientes: list[list[os.DirEntry]] = []
        def _hijos(d: Path) -> list[os.DirEntry]:
            try:
                with os.scandir(d) as it:
                    return sorted((e for e in it if e.name not in _RESERVED_DIRS and e.name not in _LIST_IGNORED),
                                  key=lambda e: e.name, reverse=True)
            except OSError:
                return []
        pendientes.append(_hijos(pila[0]))
        while pendientes and len(out) < _MAX_LIST_ENTRIES:
            nivel = pendientes[-1]
            if not nivel:
                pendientes.pop()
                continue
            e = nivel.pop()
            try:
                es_dir = e.is_dir(follow_symlinks=False)
                st = e.stat(follow_symlinks=False)
            except OSError:
                continue
            out.append(FileInfo(
                path=str(Path(e.path).relative_to(self.root)).replace("\\", "/"),
                is_dir=es_dir,
                size=st.st_size if not es_dir else 0,
                modified=st.st_mtime,
            ))
            if es_dir:
                pendientes.append(_hijos(Path(e.path)))
        return out

    @staticmethod
    def _marcar_secreto(p: Path) -> None:
        """DBG-031: leer `.env`, `*.pem`, `id_rsa*`… del proyecto marca la sesión como «lee datos privados» (trifecta): con contenido
        externo en el turno, la salida a red/MCP exige confirmación. No bloquea la lectura legítima del propio usuario."""
        from app.security.sensitive_paths import is_secret_name
        if not is_secret_name(p):
            return
        from app.security import permissions as _perm
        ses = _perm.current_session()
        if ses is not None:
            ses.reads_private = True
            ses.raised_by.append(f"lectura de secreto: {p.name}")

    def read(self, rel_path: str) -> str:
        """Lee un archivo de texto."""
        p = _resolve_inside(self.root, rel_path)
        self._marcar_secreto(p)
        if not p.exists() or not p.is_file():
            raise WorkspaceError(f"no existe el archivo: {rel_path}")
        if p.stat().st_size > _MAX_FILE_BYTES:
            raise WorkspaceError("archivo demasiado grande para leer")
        with _open_rb(p) as f:
            data = f.read(_MAX_FILE_BYTES + 1)
        if len(data) > _MAX_FILE_BYTES:
            raise WorkspaceError("archivo demasiado grande para leer")
        r = _te.decode(data)                       # 30-nov: UTF-8 (±BOM), si no Windows-1252/Latin-1; binarios fuera
        if r is None:
            raise WorkspaceError("el archivo no es texto (parece binario)")
        return r[0]

    def encoding_of(self, rel_path: str) -> str | None:
        """Codificación con la que se lee/reescribe el archivo ('utf-8', 'cp1252', 'latin-1'); None si no existe o es binario."""
        try:
            p = _resolve_inside(self.root, rel_path)
            return _te.detect(p.read_bytes()) if p.is_file() and p.stat().st_size <= _MAX_FILE_BYTES else None
        except (OSError, WorkspaceError):
            return None

    def read_range(self, rel_path: str, offset: int | None = None, limit: int | None = None,
                   *, max_chars: int = 10000) -> tuple[str, dict]:
        """N3-005: lectura MEDIADA e INCREMENTAL para las herramientas nativas. Pasa por `_resolve_inside` (rutas reservadas y
        sensibles, fuera de la raíz), aplica la cuota por archivo ANTES de leer y no carga el archivo entero: sin `offset`/`limit`
        lee solo la cabecera; con rango recorre el archivo por líneas y solo conserva el tramo pedido. Devuelve (texto, meta)."""
        p = _resolve_inside(self.root, rel_path)
        self._marcar_secreto(p)
        if not p.exists() or not p.is_file():
            raise WorkspaceError(f"no existe el archivo: {rel_path}")
        if p.stat().st_size > _MAX_FILE_BYTES:
            raise WorkspaceError("archivo demasiado grande para leer")
        if offset is None and limit is None:
            with _open_rb(p) as f:
                head = f.read(max_chars * 4 + 4)
            return _te.decode_lossy(head, partial=True)[:max_chars], {}
        ini = max(1, int(offset or 1))
        n = max(1, min(int(limit or 200), 2000))
        tramo: list[str] = []
        usados = total = 0
        import io
        with _open_rb(p) as f0:
            enc = _te.detect_stream(f0)
        with io.TextIOWrapper(_open_rb(p), encoding=enc, errors="replace") as f:
            for linea in f:
                total += 1
                if ini <= total < ini + n and usados < max_chars:
                    linea = linea.rstrip("\r\n")
                    tramo.append(linea)
                    usados += len(linea) + 1
        return "\n".join(tramo)[:max_chars], {"ini": ini, "fin": min(ini - 1 + n, total), "total": total}

    def has_output(self, rel_path: str) -> bool:
        """Archivo regular con contenido dentro de la carpeta de trabajo."""
        try:
            path = _resolve_inside(self.root, rel_path)
            return path.is_file() and path.stat().st_size > 0
        except (WorkspaceError, OSError, ValueError):
            return False

    def exists(self, rel_path: str) -> bool:
        try:
            return _resolve_inside(self.root, rel_path).exists()
        except WorkspaceError:
            return False

    def context_block(self, max_files: int = 20, inline_text_files: int = 3) -> str:
        """Genera un bloque de contexto con los archivos del workspace.

        Lista los archivos existentes (para que la IA sepa qué hay y pueda
        MODIFICARLOS por nombre en vez de crear duplicados) e incluye el
        contenido completo de los archivos de texto más recientes, para que
        "mejora el index.html" funcione sin pedirle el código al usuario.
        """
        clave = (str(self.root), max_files, inline_text_files)
        ahora = time.monotonic()
        hit = _CTX_CACHE.get(clave)
        if hit is not None and ahora - hit[0] < _CTX_TTL_S:
            if hit[2]:                                    # el bloque lleva un secreto: sigue contando como lectura privada
                self._marcar_secreto(Path(".env"))
            return hit[1]
        texto, con_secreto = self._context_block_calc(max_files, inline_text_files)
        if len(_CTX_CACHE) >= _CTX_MAX:
            _CTX_CACHE.pop(next(iter(_CTX_CACHE)), None)
        _CTX_CACHE[clave] = (ahora, texto, con_secreto)
        return texto

    def _context_block_calc(self, max_files: int, inline_text_files: int) -> tuple[str, bool]:
        from app.security.sensitive_paths import is_secret_name
        try:
            items = [f for f in self.list() if not f.is_dir]
        except WorkspaceError:
            return "", False
        if not items:
            return "", False
        # Más recientes primero
        items.sort(key=lambda f: f.modified, reverse=True)
        names = [f.path for f in items[:max_files]]
        block = ["ARCHIVOS EN TU ESPACIO DE TRABAJO (puedes leerlos y MODIFICARLOS "
                 "por su nombre; para editar uno, vuelve a emitir andromeda:write con "
                 "el MISMO path y el contenido completo ya modificado):"]
        block.append(", ".join(names))
        # Incluir contenido de los archivos de texto más recientes
        text_exts = (".html", ".htm", ".txt", ".md", ".css", ".js", ".json",
                     ".py", ".csv", ".xml", ".yaml", ".yml")
        shown = 0
        secreto = False
        for f in items:
            if shown >= inline_text_files:
                break
            if f.path.lower().endswith(text_exts) and f.size <= 20000:
                try:
                    content = self.read(f.path)
                except WorkspaceError:
                    continue
                secreto = secreto or is_secret_name(f.path)
                block.append(f"\n--- contenido de «{f.path}» ---\n{content}\n--- fin ---")
                shown += 1
        return "\n".join(block), secreto

    # ── escritura ─────────────────────────────────────────────────────────────
    @_muta
    def write(self, rel_path: str, content: str, *, overwrite: bool = True, to_utf8: bool = False, egress_approval: str | None = None) -> FileInfo:
        """Crea o sobrescribe un archivo de texto. Crea carpetas intermedias. 30-nov: un archivo existente en Windows-1252/Latin-1
        se reescribe en SU codificación; si el texto no cabe, WorkspaceEncodingError (con los caracteres) salvo `to_utf8=True`."""
        if content is None:
            content = ""
        p = _resolve_inside(self.root, rel_path)
        if p.exists() and p.is_dir():
            raise WorkspaceError("la ruta es una carpeta, no un archivo")
        if p.exists() and not overwrite:
            raise WorkspaceError("el archivo ya existe (overwrite=false)")
        self._nombre_nuevo_ok(p)
        previo = None
        if p.is_file() and p.stat().st_size <= _MAX_FILE_BYTES:
            with _open_rb(p) as _f0:                    # TOCTOU: O_NOFOLLOW + fstat, no read_bytes() sobre una ruta ya resuelta
                previo = _f0.read(_MAX_FILE_BYTES + 1)
        enc = _te.UTF8 if to_utf8 or previo is None else (_te.detect(previo) or _te.UTF8)
        try:
            data = _te.encode(content, enc)
        except _te.EncodingMismatch as exc:
            raise WorkspaceEncodingError(exc) from None
        if len(data) > _MAX_FILE_BYTES:
            raise WorkspaceError("contenido demasiado grande")

        p.parent.mkdir(parents=True, exist_ok=True)
        if previo is not None and previo == data:
            pass                                   # idéntico: ni versión ni reescritura
        else:
            self._egress_write(p, data, "write_file", egress_approval)   # F93/F10 + AND-71: puente de salida
        st = p.stat()
        return FileInfo(
            path=str(p.relative_to(self.root)).replace("\\", "/"),
            is_dir=False, size=st.st_size, modified=st.st_mtime,
        )

    @_muta
    def write_document(self, rel_path: str, text: str, *, egress_approval: str | None = None) -> FileInfo:
        """Genera un .docx/.xlsx/.pdf desde texto y lo guarda con versión (nunca escribe directo)."""
        from app.docspec.builder import build_document
        p = _resolve_inside(self.root, rel_path)
        self._nombre_nuevo_ok(p)
        if p.is_dir():
            raise WorkspaceError("la ruta es una carpeta, no un archivo")
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d) / p.name
            build_document(tmp, text)
            data = tmp.read_bytes()
        p.parent.mkdir(parents=True, exist_ok=True)
        self._egress_write(p, data, "write_file", egress_approval)
        st = p.stat()
        return FileInfo(path=self._rel(p), is_dir=False, size=st.st_size, modified=st.st_mtime)

    @_muta
    def write_bytes(self, rel_path: str, data: bytes, label: str = "create_document", *, egress_approval: str | None = None) -> FileInfo:
        """Escribe bytes ya generados (renderizadores deterministas) con versión previa y escritura atómica."""
        p = _resolve_inside(self.root, rel_path)
        self._nombre_nuevo_ok(p)
        if p.is_dir():
            raise WorkspaceError("la ruta es una carpeta, no un archivo")
        p.parent.mkdir(parents=True, exist_ok=True)
        self._egress_write(p, data, label, egress_approval)
        st = p.stat()
        return FileInfo(path=self._rel(p), is_dir=False, size=st.st_size, modified=st.st_mtime)

    def read_image_bytes(self, rel_path: str, max_bytes: int = 10 << 20) -> bytes:
        """Imagen PNG/JPEG del proyecto para incrustarla en un documento. Nunca sale del proyecto; se comprueba la firma real."""
        p = _resolve_inside(self.root, rel_path)
        if not p.is_file():
            raise WorkspaceError(f"no existe la imagen «{rel_path}» en el proyecto")
        if p.stat().st_size > max_bytes:
            raise WorkspaceError(f"la imagen «{rel_path}» pesa más de {max_bytes >> 20} MB")
        with _open_rb(p) as _f:
            data = _f.read(max_bytes + 1)
        if len(data) > max_bytes:
            raise WorkspaceError(f"la imagen «{rel_path}» pesa más de {max_bytes >> 20} MB")
        if not (data.startswith(b"\x89PNG\r\n\x1a\n") or data.startswith(b"\xff\xd8\xff")):
            raise WorkspaceError(f"«{rel_path}» no es un PNG/JPEG válido")
        return data

    def _egress_write(self, p: Path, data: bytes, label: str, approval: str | None) -> None:
        """AND-71: la escritura pasa por el puente de salida (secretos, +x, tamaño, autoprotección, propietario); EgressBlocked → WorkspaceError."""
        from app.core.egress_bridge import EgressBlocked, bridge
        try:
            dec = bridge().guard_write(self.root, p, data, approval=approval)
        except EgressBlocked as exc:
            raise WorkspaceError("salida bloqueada por la política de salida: " + str(exc)) from exc
        self._versioned_write(p, data, label)
        bridge().after_write(self.root, p, dec)

    def _versioned_write(self, p: Path, data: bytes, label: str = "write_file") -> None:
        from app.data.version_store import MAX_FILE_BYTES, VersionError
        grande = len(data) > MAX_FILE_BYTES or (p.is_file() and p.stat().st_size > MAX_FILE_BYTES)
        if self.versions is None or grande:
            if grande and self.versions is not None:
                logger.warning("%s: archivo > %d MB, se guarda sin versión", p.name, MAX_FILE_BYTES >> 20)
            self._atomic_write_bytes(p, data, self.root)
            return
        try:
            self.versions.write(self._cp(label), self._rel(p), data, label)
        except VersionError as exc:
            raise WorkspaceError(str(exc)) from exc

    @staticmethod
    def _atomic_write_bytes(p: Path, data: bytes, root: Path | None = None) -> None:
        """Temporal en el mismo directorio + fsync + os.replace. TOCTOU (4-dic): tras crear el temporal se comprueba POR DESCRIPTOR que
        quedó dentro de `root` (un componente de la ruta pudo pasar a ser un symlink tras `_resolve_inside`: se borra y se aborta) y que
        el destino no es un enlace ni un archivo no regular."""
        from app.data.version_store import target_mode
        fd, tmp = tempfile.mkstemp(prefix=f".{p.name}.", suffix=".tmp", dir=str(p.parent))
        try:
            if root is not None:
                real = _fd_realpath(fd)
                r = os.path.realpath(str(root))
                if real is not None and not real.startswith(r.rstrip(os.sep) + os.sep):
                    raise WorkspaceError("ruta fuera del workspace (un componente cambió durante la escritura)")
            if os.path.islink(p):
                raise WorkspaceError("el destino es un enlace simbólico: no se escribe a través de él")
            with contextlib.suppress(OSError):            # AUD-FILES-01: conserva +x y respeta la umask (mkstemp crea 0600)
                os.chmod(tmp, target_mode(p))
            with os.fdopen(fd, "wb") as f:
                fd = -1                          # desde aquí lo cierra `f`
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, p)
        except BaseException:
            try:
                if fd >= 0:
                    os.close(fd)                 # abierto, Windows no borra el temporal
                os.unlink(tmp)
            except OSError:
                pass
            raise

    @_muta
    def mkdir(self, rel_path: str) -> FileInfo:
        """Crea una carpeta (y las intermedias)."""
        p = _resolve_inside(self.root, rel_path)
        self._nombre_nuevo_ok(p)
        try:
            p.mkdir(parents=True, exist_ok=True)
        except (FileExistsError, NotADirectoryError):
            raise WorkspaceError("ya existe un archivo con ese nombre") from None
        return FileInfo(path=str(p.relative_to(self.root)).replace("\\", "/"),
                        is_dir=True, modified=p.stat().st_mtime)

    @_muta
    def move(self, src: str, dst: str, *, overwrite: bool = False) -> FileInfo:
        """Mueve/renombra un archivo o carpeta dentro del workspace.

        F94: si el destino existe, error salvo overwrite=True (solo archivos);
        al sobrescribir, el destino se guarda antes en el historial.
        """
        ps = _resolve_inside(self.root, src)
        pd = _resolve_inside(self.root, dst)
        self._nombre_nuevo_ok(pd)
        if not ps.exists():
            raise WorkspaceError(f"no existe el origen: {src}")
        if pd.exists() and pd != ps:
            if not overwrite:
                raise WorkspaceError(f"el destino ya existe: {dst} (usa overwrite=true)")
            if pd.is_dir() or ps.is_dir():
                raise WorkspaceError("no se sobrescriben carpetas")
        pd.parent.mkdir(parents=True, exist_ok=True)
        if self.versions is not None and ps.is_file() and not ps.is_symlink():
            from app.data.version_store import VersionError
            try:
                cp = self._cp("move")
                if pd != ps:       # F94 + N42-004: el destino queda en el historial y NO se quita antes de validar el origen
                    self.versions.move(cp, self._rel(ps), self._rel(pd), "move", overwrite=pd.exists())
            except VersionError as exc:
                raise WorkspaceError(str(exc)) from exc
        else:
            shutil.move(str(ps), str(pd))
        is_dir = pd.is_dir()
        return FileInfo(path=str(pd.relative_to(self.root)).replace("\\", "/"),
                        is_dir=is_dir,
                        size=pd.stat().st_size if pd.is_file() else 0,
                        modified=pd.stat().st_mtime)

    @_muta
    def copy(self, src: str, dst: str, *, overwrite: bool = True) -> FileInfo:
        """Copia un archivo (cualquier contenido, binarios incluidos) o una carpeta (F7).

        Usa shutil.copy2, no lectura de texto. Si el destino es un archivo que
        existe y overwrite=True, su versión anterior queda en el historial.
        """
        ps = _resolve_inside(self.root, src)
        pd = _resolve_inside(self.root, dst)
        self._nombre_nuevo_ok(pd)
        if not ps.exists():
            raise WorkspaceError(f"no existe el origen: {src}")
        if ps.is_file() and ps.stat().st_size > _MAX_FILE_BYTES:
            raise WorkspaceError("archivo demasiado grande para copiar")
        if pd.exists() and not overwrite:
            raise WorkspaceError(f"el destino ya existe: {dst} (usa overwrite=true)")
        pd.parent.mkdir(parents=True, exist_ok=True)
        if ps.is_dir():
            if pd.exists():
                raise WorkspaceError("el destino ya existe: no se mezclan carpetas")
            if pd == ps or ps in pd.parents:
                raise WorkspaceError("no se puede copiar una carpeta dentro de sí misma")
            self._copy_tree_staged(ps, pd)
        else:
            if pd.is_dir():
                raise WorkspaceError("el destino es una carpeta")
            with _open_rb(ps) as _fc:                # TOCTOU: sin seguir un enlace puesto tras la comprobación
                _datos = _fc.read(_MAX_FILE_BYTES + 1)
            self._versioned_write(pd, _datos, "copy")
            with contextlib.suppress(OSError):
                shutil.copystat(str(ps), str(pd))
        return FileInfo(path=str(pd.relative_to(self.root)).replace("\\", "/"),
                        is_dir=pd.is_dir(),
                        size=pd.stat().st_size if pd.is_file() else 0,
                        modified=pd.stat().st_mtime)

    @staticmethod
    def _is_link_like(entry: os.DirEntry) -> bool:
        """Enlace simbólico, junction o punto de reanálisis de Windows (no se siguen nunca)."""
        try:
            if entry.is_symlink():
                return True
            st = entry.stat(follow_symlinks=False)
            return bool(getattr(st, "st_file_attributes", 0) & 0x400)      # FILE_ATTRIBUTE_REPARSE_POINT
        except OSError:
            return True

    def _copy_tree_staged(self, ps: Path, pd: Path) -> None:
        """N3-026: copia de carpeta sin seguir enlaces. Valida CADA descendiente (enlaces/junctions/ficheros especiales →
        error, nada se desreferencia hacia fuera), con topes de entradas, bytes y profundidad, y copia a un directorio
        temporal hermano que solo se renombra al destino si todo salió bien."""
        entradas = [0]
        total = [0]

        def _copiar(origen: Path, destino: Path, nivel: int) -> None:
            if nivel > _MAX_COPY_DEPTH:
                raise WorkspaceError("carpeta demasiado profunda para copiar")
            destino.mkdir(exist_ok=True)
            with os.scandir(origen) as it:
                hijos = sorted(it, key=lambda e: e.name)
            for e in hijos:
                if e.name in _RESERVED_DIRS:
                    continue
                entradas[0] += 1
                if entradas[0] > _MAX_COPY_ENTRIES:
                    raise WorkspaceError("demasiadas entradas para copiar la carpeta")
                if self._is_link_like(e):
                    raise WorkspaceError(f"la carpeta contiene un enlace simbólico o junction ({e.name}): no se copia para no sacar datos de fuera")
                if e.is_dir(follow_symlinks=False):
                    _copiar(Path(e.path), destino / e.name, nivel + 1)
                elif e.is_file(follow_symlinks=False):
                    size = e.stat(follow_symlinks=False).st_size
                    total[0] += size
                    if size > _MAX_FILE_BYTES or total[0] > _MAX_COPY_BYTES:
                        raise WorkspaceError("la carpeta pesa demasiado para copiarla")
                    shutil.copy2(e.path, destino / e.name, follow_symlinks=False)
                else:
                    raise WorkspaceError(f"entrada no copiable (archivo especial): {e.name}")

        staging = Path(tempfile.mkdtemp(prefix=f".{pd.name}.copia.", dir=str(pd.parent)))
        try:
            _copiar(ps, staging, 0)
            if pd.exists():
                raise WorkspaceError("el destino ya existe: no se mezclan carpetas")
            os.rename(staging, pd)
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise

    # ── borrado (reversible por defecto) ───────────────────────────────────────
    @_muta
    def delete(self, rel_path: str, *, permanent: bool = False) -> dict:
        """
        Borra un archivo o carpeta.

        Por defecto NO es destructivo: mueve el elemento a una papelera interna
        (.andromeda_trash) de la que se puede restaurar. Con permanent=True se
        elimina de verdad (irreversible).
        """
        p = _resolve_inside(self.root, rel_path)
        if not p.exists():
            raise WorkspaceError(f"no existe: {rel_path}")

        if permanent:
            if p.is_dir():
                shutil.rmtree(p)
            else:
                p.unlink()
            return {"deleted": rel_path, "permanent": True}

        # Papelera: conserva la ruta relativa completa + timestamp en un nombre plano. N42-005: codificación INYECTIVA y
        # versionada («.v2»): '%'→'%25', '~'→'%7E' y solo después '/'→'~'. Así `a~b.txt` y `a/b.txt` no comparten nombre.
        trash = self.root / _TRASH_DIRNAME
        trash.mkdir(parents=True, exist_ok=True)
        stamp = int(time.time() * 1000)
        rel = str(p.relative_to(self.root)).replace("\\", "/")
        safe_name = rel.replace("%", "%25").replace("~", "%7E").replace("/", "~")
        target = trash / f"{stamp}.v2__{safe_name}"
        while target.exists():               # dos borrados en el mismo ms no se pisan
            stamp += 1
            target = trash / f"{stamp}.v2__{safe_name}"
        shutil.move(str(p), str(target))
        return {"deleted": rel_path, "permanent": False,
                "trash_id": target.name}

    @_muta
    def restore(self, trash_id: str, dest: str | None = None) -> FileInfo:
        """Restaura un elemento de la papelera."""
        if not isinstance(trash_id, str) or not trash_id or "/" in trash_id or "\\" in trash_id or ".." in trash_id:
            raise WorkspaceError("trash_id inválido")
        src = (self.root / _TRASH_DIRNAME / trash_id)
        if not src.exists():
            raise WorkspaceError("no existe en la papelera")
        head, _, encoded = trash_id.partition("__") if "__" in trash_id else ("", "", trash_id)
        if head.endswith(".v2"):
            if re.search(r"%(?!25|7E)", encoded):
                raise WorkspaceError("el nombre guardado en la papelera está dañado: indica un destino")
            original = encoded.replace("~", "/").replace("%7E", "~").replace("%25", "%")
        elif "~" in encoded and not dest:
            # Formato antiguo: '~' valía por '/' y por un '~' literal. No se adivina: se pide el destino.
            raise WorkspaceError("entrada antigua de la papelera con nombre ambiguo ('~'): indica el destino al restaurar")
        else:
            original = encoded.replace("~", "/")
        pd = _resolve_inside(self.root, dest or original)
        if pd.exists():                      # F95: nunca pisar lo creado después
            n = 1
            while True:
                marca = "(restaurado)" if n == 1 else f"(restaurado {n})"
                cand = pd.with_name(f"{pd.stem} {marca}{pd.suffix}")
                if not cand.exists():
                    pd = cand
                    break
                n += 1
        pd.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(pd))
        return FileInfo(path=str(pd.relative_to(self.root)).replace("\\", "/"),
                        is_dir=pd.is_dir(),
                        size=pd.stat().st_size if pd.is_file() else 0,
                        modified=pd.stat().st_mtime)
