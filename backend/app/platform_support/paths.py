"""core/paths.py — resolvedor ÚNICO de la carpeta de datos, rutas de configuración y búsqueda de ejecutables (CORE-01).

Antes cada módulo repetía `os.environ.get("ANDROMEDA_DATA_DIR") or "~/.andromeda"` (unos 40 sitios), `auth` usaba la ruta
RELATIVA "data" y la app de escritorio usaba otra carpeta (Application Support / AppData / ~/.local/share). Resultado: el
CLI lanzado desde un terminal no encontraba el `runtime.json` de la app de escritorio, y servidor y escritorio podían
leer datos distintos. Ahora todos los modos (escritorio, Docker, CLI, desarrollo y pruebas) resuelven aquí.

Orden de resolución de `data_dir()`:
1. `ANDROMEDA_DATA_DIR` si está definida (Docker, pruebas, y la app de escritorio, que la fija con este mismo módulo).
2. La carpeta estándar del sistema (`platform_data_dir()`) si ya tiene datos.
3. La carpeta antigua `~/.andromeda` si tiene datos y la estándar no: se LEE EN SU SITIO, con aviso en el registro.
   Nunca se mueve ni se borra nada (CORE-01: «nunca pierdas datos»).
4. Si no hay datos en ninguna: la estándar.

Este archivo solo usa la biblioteca estándar: `desktop.py` lo carga por ruta ANTES de importar el paquete `app` (cuyo
`config.py` lee el entorno al importarse). Por eso también va como archivo de datos en build_desktop.spec.
"""
from __future__ import annotations

import logging
import os
import shutil
import sys
from pathlib import Path

logger = logging.getLogger("andromeda.paths")

APP_DIR_NAME = "Andromeda"
LEGACY_DIR_NAME = ".andromeda"
ENV_VAR = "ANDROMEDA_DATA_DIR"
# Archivos que delatan una carpeta de datos en uso (no basta con que exista: la app de escritorio la crea vacía).
_MARCAS = ("memory.db", "users.db", "ui_state.json", "chats.db", "mcp_secrets.json", "runtime.json", "backups", "projects",
           "user_skills", "memory_profile.json")
_avisado: set[str] = set()


def platform_data_dir(*, home: Path | None = None, platform: str | None = None, environ: dict | None = None) -> Path:
    """Carpeta estándar del sistema para datos de usuario (la que siempre usó la app de escritorio)."""
    home = Path(home) if home is not None else Path.home()
    platform = platform or sys.platform
    env = os.environ if environ is None else environ
    if platform == "win32":
        base = Path(env.get("APPDATA") or (home / "AppData" / "Roaming"))
    elif platform == "darwin":
        base = home / "Library" / "Application Support"
    else:
        base = Path(env.get("XDG_DATA_HOME") or (home / ".local" / "share"))
    return base / APP_DIR_NAME


def legacy_data_dir(*, home: Path | None = None) -> Path:
    return (Path(home) if home is not None else Path.home()) / LEGACY_DIR_NAME


def has_data(d: Path) -> bool:
    try:
        return d.is_dir() and any((d / m).exists() for m in _MARCAS)
    except OSError:
        return False


def data_dir(*, home: Path | None = None, platform: str | None = None, environ: dict | None = None) -> Path:
    """Carpeta de datos de Andromeda. No la crea (usa `ensure_data_dir()` para eso). Sin caché: el entorno puede
    cambiar (pruebas, `desktop.py` antes de arrancar el servidor)."""
    env = os.environ if environ is None else environ
    fijada = (env.get(ENV_VAR) or "").strip()
    if fijada:
        return Path(fijada).expanduser()
    estandar = platform_data_dir(home=home, platform=platform, environ=env)
    antigua = legacy_data_dir(home=home)
    if has_data(estandar):
        if has_data(antigua) and f"ambas:{antigua}" not in _avisado:
            _avisado.add(f"ambas:{antigua}")
            logger.warning(f"Hay datos de Andromeda en {estandar} (en uso) y también en la carpeta antigua {antigua}, "
                           "que NO se toca: si los necesitas, arranca con ANDROMEDA_DATA_DIR apuntando a ella.")
        return estandar
    if has_data(antigua):
        if str(antigua) not in _avisado:
            _avisado.add(str(antigua))
            logger.warning(f"Datos de Andromeda en la carpeta antigua {antigua}: se usan en su sitio (no se mueven). "
                           f"La carpeta estándar es {estandar}.")
        return antigua
    return estandar


DATA_DIR_MODE = 0o700


def harden_dir(d: Path, mode: int = DATA_DIR_MODE) -> str:
    """PMN-029 / S-04: deja la carpeta de datos accesible solo por su dueño (0o700) en POSIX.
    Devuelve el resultado: "applied" | "already" | "skipped:<motivo>". No sigue enlaces simbólicos, no toca carpetas de otro
    usuario ni carpetas con sticky bit (p. ej. /tmp) y NO afirma nada en Windows (allí mandan las ACL heredadas)."""
    if os.name != "posix":
        return "skipped:acl-windows"
    try:
        st = os.lstat(d)
        import stat as _st
        if _st.S_ISLNK(st.st_mode):
            return "skipped:symlink"
        if st.st_uid != os.geteuid():
            return "skipped:not-owner"
        if st.st_mode & _st.S_ISVTX:
            return "skipped:sticky"
        if _st.S_IMODE(st.st_mode) == mode:
            return "already"
        os.chmod(d, mode)
        return "applied"
    except OSError as exc:
        logger.warning(f"No se pudieron fijar los permisos de {d}: {exc}")
        return "skipped:error"


def ensure_data_dir(**kw) -> Path:
    d = data_dir(**kw)
    d.mkdir(parents=True, exist_ok=True, mode=DATA_DIR_MODE)
    harden_dir(d)
    return d


def config_path(name: str, **kw) -> Path:
    """Ruta de un archivo o subcarpeta DENTRO de la carpeta de datos. Rechaza rutas absolutas y `..`."""
    rel = Path(name)
    if rel.is_absolute() or rel.anchor or ".." in rel.parts or not name.strip():
        raise ValueError(f"ruta de configuración no válida: {name!r}")
    return data_dir(**kw) / rel


def display(target: str, root=None) -> str:
    """Una ruta para enseñarla: relativa a `root` o con `~`, siempre con «/». Lo que no es una ruta de ahí se queda igual."""
    t = target.replace(os.sep, "/")
    for base, pre in ((str(root or ""), ""), (os.path.expanduser("~"), "~/")):
        base = base.replace(os.sep, "/").rstrip("/")
        if base and t.startswith(base + "/"):
            return pre + t[len(base) + 1:]
    return target


# ── ejecutables ──────────────────────────────────────────────────────────────
# Una app abierta desde el Finder o el Explorador hereda un PATH mínimo y no ve Homebrew, ~/.local/bin, nvm…
_UNIX_DIRS = ("/opt/homebrew/bin", "/opt/homebrew/sbin", "/usr/local/bin", "/usr/local/sbin", "/usr/bin", "/bin",
              "/usr/sbin", "/sbin", "/Applications/Docker.app/Contents/Resources/bin",
              "/Applications/Ollama.app/Contents/Resources", "~/.local/bin", "~/.cargo/bin", "~/.nvm/current/bin",
              "~/.volta/bin", "~/.bun/bin", "~/.deno/bin", "~/go/bin", "~/google-cloud-sdk/bin",
              "/opt/homebrew/share/google-cloud-sdk/bin")


def tool_dirs(*, platform: str | None = None, environ: dict | None = None) -> list[str]:
    """Carpetas habituales de herramientas (existan o no), por plataforma."""
    platform = platform or sys.platform
    env = os.environ if environ is None else environ
    if platform == "win32":
        la, ad = env.get("LOCALAPPDATA", ""), env.get("APPDATA", "")
        home = env.get("USERPROFILE") or str(Path.home())
        cands = [os.path.join(ad, "npm") if ad else "", os.path.join(la, "Programs", "Python") if la else "",
                 os.path.join(home, ".local", "bin"), os.path.join(home, ".cargo", "bin"),
                 os.path.join(la, "Programs", "Ollama") if la else ""]
        return [c for c in cands if c]
    return [os.path.expanduser(p) for p in _UNIX_DIRS]


def search_path(*, environ: dict | None = None, extra: tuple[str, ...] = ()) -> str:
    """PATH ampliado: primero el del usuario (respeta su orden), después las carpetas habituales que existan."""
    env = os.environ if environ is None else environ
    cur = [p for p in (env.get("PATH") or "").split(os.pathsep) if p]
    seen, out = set(), []
    for p in [*cur, *extra, *tool_dirs(environ=env)]:
        if p and p not in seen and os.path.isdir(p):
            seen.add(p)
            out.append(p)
    return os.pathsep.join(out)


def path_search(name: str, *, environ: dict | None = None, extra: tuple[str, ...] = ()) -> str | None:
    """`shutil.which` sobre el PATH ampliado. Descarta los atajos de la Microsoft Store (WindowsApps), que abren la
    tienda en vez de ejecutar el programa."""
    ruta = shutil.which(name, path=search_path(environ=environ, extra=extra))
    if ruta and "windowsapps" in ruta.lower():
        return None
    return ruta


# ── registros ────────────────────────────────────────────────────────────────
def rotate_file(path: Path, *, max_bytes: int = 10 * 1024 * 1024, keep: int = 3) -> bool:
    """CORE-05: si `path` pasa de `max_bytes`, lo rota a .1, .2… (conserva `keep` copias; la más vieja se descarta).
    Pensado para llamarse ANTES de abrir el registro (andromeda.log). Devuelve True si rotó."""
    path = Path(path)
    try:
        if not path.exists() or path.stat().st_size <= max_bytes:
            return False
        for i in range(keep - 1, 0, -1):
            src = path.with_name(f"{path.name}.{i}")
            if src.exists():
                os.replace(src, path.with_name(f"{path.name}.{i + 1}"))
        os.replace(path, path.with_name(f"{path.name}.1"))
        viejo = path.with_name(f"{path.name}.{keep + 1}")
        if viejo.exists():
            viejo.unlink()
        return True
    except OSError:
        return False


def bundle_config() -> Path:
    """Configuración distribuida junto al ejecutable o en la raíz del proyecto."""
    import sys
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[3])) / "config"
