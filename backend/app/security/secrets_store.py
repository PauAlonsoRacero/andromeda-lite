"""
secrets_store.py — Almacén local de claves de API (MCP, búsqueda con clave propia).

F46: almacén PREFERENTE = llavero del sistema (Keychain en macOS, Credential Manager en Windows, Secret Service en Linux)
mediante `keyring`; respaldo = JSON con permisos 0600 si el llavero no está disponible o falla (p. ej. en el binario de
PyInstaller o en un Linux sin Secret Service). Al arrancar con llavero utilizable se MIGRAN las claves del archivo (se verifica
la lectura antes de borrarlas del archivo). Qué protege cada modo, sin adornos:

  · llavero: el secreto queda atado a la sesión del usuario y fuera de copias de archivos sueltas (copia de la carpeta de datos,
    sincronización en la nube). Otro programa que corra COMO ese usuario puede pedirlo según las reglas del sistema.
  · archivo: protegido sólo por los permisos del sistema de ficheros (0600 en macOS/Linux; en Windows `chmod` NO aplica
    permisos reales — hay ACL). Cifrarlo con una clave que la propia app debe poder leer no añadiría seguridad real.

F45: las claves no se vuelcan en `os.environ`: se resuelven con `get()` al lanzar cada proceso y sólo llegan al conector que
las declara. Una variable exportada al arrancar la app tiene prioridad sobre la guardada.

NO verificado aquí: el empaquetado del backend de `keyring` en macOS y Windows reales (ver build_desktop.spec y la lista de
pasos de release); si falla en el binario, la app sigue funcionando con el archivo y `protection()` lo dice.
"""
from __future__ import annotations

import contextlib
import json
import logging
import os
import stat
import threading
from pathlib import Path

logger = logging.getLogger("andromeda.secrets")

_lock = threading.Lock()
_path: Path | None = None
_kr = None                      # módulo keyring si hay un llavero utilizable; None = modo archivo
_kr_name = ""
_kr_problem = ""
SERVICE = "andromeda-lite"
_PROBE = "__andromeda_probe__"


def _probe_keyring() -> None:
    """Elige el llavero si existe y funciona de verdad (escritura→lectura→borrado de prueba)."""
    global _kr, _kr_name, _kr_problem
    _kr, _kr_name, _kr_problem = None, "", ""
    if (os.environ.get("ANDROMEDA_SECRETS_BACKEND") or "").lower() == "file":
        _kr_problem = "desactivado por ANDROMEDA_SECRETS_BACKEND=file"
        return
    try:
        import keyring
        backend = keyring.get_keyring()
        nombre = f"{type(backend).__module__}.{type(backend).__name__}"
        if getattr(backend, "priority", 1) <= 0 or ".fail." in nombre or ".null." in nombre:
            _kr_problem = f"no hay llavero del sistema utilizable ({nombre})"
            return
        if ".macOS." in nombre:                               # sin llavero, escribir abriría un aviso de macOS por intento
            from app.security import mac_keychain
            estado = mac_keychain.state()
            if estado == "missing":
                _kr_problem = "macOS no tiene un llavero predeterminado"
                return
            if estado == "locked":                            # existe: no se prueba para no pedir la contraseña al arrancar
                _kr, _kr_name = keyring, nombre
                return
            silencio = mac_keychain.no_prompts()
        else:
            silencio = contextlib.nullcontext()
        with silencio:
            keyring.set_password(SERVICE, _PROBE, "ok")
            ok = keyring.get_password(SERVICE, _PROBE) == "ok"
            keyring.delete_password(SERVICE, _PROBE)
        if not ok:
            _kr_problem = f"el llavero no devolvió lo guardado ({nombre})"
            return
        _kr, _kr_name = keyring, nombre
    except Exception as exc:                                  # noqa: BLE001 — cualquier fallo → archivo
        _kr_problem = f"{type(exc).__name__}: {exc}"[:200]


def _index_path() -> Path | None:
    return None if _path is None else _path.with_name("mcp_secrets.index.json")


def _index_read() -> set[str]:
    p = _index_path()
    try:
        return set(json.loads(p.read_text(encoding="utf-8"))) if p and p.exists() else set()
    except Exception:                                         # noqa: BLE001
        return set()


def _index_write(names: set[str]) -> None:
    p = _index_path()
    if p is None:
        return
    p.parent.mkdir(parents=True, exist_ok=True)
    from app.platform_support.fsutil import atomic_write_json  # CORE-04
    atomic_write_json(p, sorted(names))                                # sólo NOMBRES, nunca valores


class SecretDeletePending(RuntimeError):
    """El llavero no confirmó el borrado: la clave deja de resolverse pero queda pendiente de reintento (N3-015)."""


def _pending_path() -> Path | None:
    return None if _path is None else _path.with_name("mcp_secrets.pending-delete.json")


def _pending_read() -> set[str]:
    p = _pending_path()
    try:
        return {str(x) for x in json.loads(p.read_text(encoding="utf-8"))} if p and p.exists() else set()
    except Exception:                                         # noqa: BLE001
        return set()


def _pending_write(names: set[str]) -> None:
    p = _pending_path()
    if p is None:
        return
    if not names:
        try:
            p.unlink()
        except OSError:
            pass
        return
    p.parent.mkdir(parents=True, exist_ok=True)
    from app.platform_support.fsutil import atomic_write_json
    atomic_write_json(p, sorted(names))                       # sólo NOMBRES


def _kr_remove(key: str) -> bool:
    """Borra del llavero y CONFIRMA que ya no hay valor. False si no se pudo confirmar (N3-014/015)."""
    try:
        _kr.delete_password(SERVICE, key)
    except Exception as exc:                                  # noqa: BLE001 — puede ser «no existe»; se confirma abajo
        logger.warning(f"Borrado en el llavero falló ({type(exc).__name__})")
    try:
        return not _kr.get_password(SERVICE, key)
    except Exception:                                         # noqa: BLE001
        return False


def _retry_pending() -> int:
    """Reintenta los borrados que el llavero no confirmó (journal durable). Devuelve cuántos quedan pendientes."""
    pend = _pending_read()
    if not pend or _kr is None:
        return len(pend)
    for k in sorted(pend):
        if _kr_remove(k):
            pend.discard(k)
            _index_write(_index_read() - {k})
    _pending_write(pend)
    return len(pend)


def _migrate_file_to_keyring() -> int:
    """Pasa las claves del archivo al llavero (verificando) y las quita del archivo. Silencioso."""
    pendientes = _read()
    if _kr is None or not pendientes:
        return 0
    movidas, nombres = 0, _index_read()
    for k, v in list(pendientes.items()):
        try:
            _kr.set_password(SERVICE, k, v)
            if _kr.get_password(SERVICE, k) != v:
                raise RuntimeError("lectura distinta")
        except Exception as exc:                              # noqa: BLE001 — esa clave se queda en el archivo
            logger.warning(f"No se pudo migrar una clave al llavero ({type(exc).__name__}); queda en el archivo")
            continue
        nombres.add(k)
        pendientes.pop(k)
        movidas += 1
    if movidas:
        _index_write(nombres)
        if pendientes:
            _write(pendientes)
        else:
            try:
                _path.unlink()
            except OSError:
                pass
        logger.info(f"  {movidas} clave(s) movidas al llavero del sistema")
    return movidas


def protection() -> dict:
    """Qué protege hoy a las claves, para mostrarlo con honestidad en Ajustes."""
    en_archivo = len(_read())
    if _kr is not None:
        modo = "mixed" if en_archivo else "keyring"
        texto = ("Las claves se guardan en el llavero del sistema: quedan atadas a tu sesión y fuera de las copias de la carpeta "
                 "de datos. Otro programa que se ejecute como tú podría pedirlas según las reglas del sistema.")
        if en_archivo:
            texto += f" {en_archivo} clave(s) siguen en el archivo local porque el llavero falló al moverlas."
    else:
        modo = "file"
        texto = ("Las claves se guardan en un archivo local protegido solo por los permisos del sistema de ficheros "
                 "(en Windows esos permisos no se aplican como en macOS/Linux). Cualquiera con acceso a tu carpeta de datos "
                 "puede leerlas.")
    return {"mode": modo, "backend": _kr_name or "archivo", "problem": _kr_problem, "text": texto}


def init(data_dir: str | Path) -> int:
    """Fija la ruta del almacén. Devuelve el número de claves guardadas.

    No toca `os.environ` (F45). La clave guardada tiene prioridad sobre una variable
    de entorno con el mismo nombre (SEC-03): ver `get()`.
    """
    global _path
    _path = Path(data_dir) / "mcp_secrets.json"
    _probe_keyring()
    if _kr is not None:
        _retry_pending()
        _migrate_file_to_keyring()
    elif _kr_problem:
        logger.info(f"  Claves en archivo local (llavero no usado: {_kr_problem})")
    n = len(list_configured())
    if n:
        logger.info(f"  Claves MCP en el almacén local: {n}")
    return n


def _stored(key: str) -> str | None:
    """Valor guardado por el usuario (llavero del sistema o, sin llavero, el archivo 0600)."""
    if key in _pending_read():
        return None                                           # borrado pedido por el usuario, pendiente en el llavero
    if _kr is not None and key in _index_read():
        try:
            v = _kr.get_password(SERVICE, key)
            if v:
                return v
        except Exception as exc:                              # noqa: BLE001
            logger.warning(f"Lectura del llavero falló ({type(exc).__name__}); se mira el archivo")
    return _read().get(key) or None


def get(key: str) -> str | None:
    """Valor de una clave. SEC-03 (Plan Maestro v10): primero lo guardado en Conectores, después el entorno.

    Antes ganaba el entorno: una variable vieja exportada en el perfil de la terminal tapaba la clave que el usuario
    acababa de escribir en la interfaz, sin aviso. El entorno queda como respaldo (despliegues sin interfaz, CI)."""
    return _stored(key) or os.environ.get(key) or None


def source_of(key: str) -> str | None:
    """'store', 'env' o None. Para que la interfaz diga de dónde sale la clave, sin mostrar su valor."""
    if _stored(key):
        return "store"
    return "env" if os.environ.get(key) else None


def _read() -> dict[str, str]:
    if _path is None or not _path.exists():
        return {}
    try:
        data = json.loads(_path.read_text(encoding="utf-8"))
        return {k: str(v) for k, v in data.items() if isinstance(k, str)}
    except Exception as exc:
        logger.warning(f"No se pudo leer el almacén de claves: {exc}")
        return {}


def _write(data: dict[str, str]) -> None:
    if _path is None:
        raise RuntimeError("Almacén de claves no inicializado")
    _path.parent.mkdir(parents=True, exist_ok=True)
    from app.platform_support.fsutil import atomic_write_text as _awt  # CORE-04
    _awt(_path, json.dumps(data, ensure_ascii=False, indent=2))
    try:
        # 0600: lectura/escritura solo para el propietario.
        _path.chmod(stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass   # algunos sistemas de ficheros (p. ej. FAT) no soportan chmod


# S16: el nombre de una clave acaba siendo una variable de entorno del conector que la declara. Estos nombres
# cambian cómo arranca un programa (cargar librerías, código o rutas) y no pueden ser «claves».
_KEY_RE = __import__("re").compile(r"[A-Za-z][A-Za-z0-9_]{0,63}")
DANGEROUS_ENV = frozenset({"PATH", "HOME", "SHELL", "USER", "TMPDIR", "PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP",
                           "PYTHONINSPECT", "NODE_OPTIONS", "NODE_PATH", "BASH_ENV", "ENV", "PERL5OPT", "PERL5LIB",
                           "RUBYOPT", "RUBYLIB", "JAVA_TOOL_OPTIONS", "_JAVA_OPTIONS", "GIT_SSH", "GIT_SSH_COMMAND",
                           "GIT_EXEC_PATH", "LD_PRELOAD", "LD_LIBRARY_PATH", "LD_AUDIT", "COMSPEC", "PATHEXT"})
DANGEROUS_PREFIXES = ("LD_", "DYLD_", "BASH_FUNC_")      # PYTHONUNBUFFERED, NODE_ENV o NPM_CONFIG_REGISTRY son legítimos


def is_dangerous_env(name: str) -> bool:
    up = (name or "").upper()
    return up in DANGEROUS_ENV or up.startswith(DANGEROUS_PREFIXES)


def validate_key_name(key: str) -> str:
    key = (key or "").strip()
    if not _KEY_RE.fullmatch(key):
        raise ValueError("Nombre de variable no válido: letras, números y «_», empezando por letra (máx. 64)")
    up = key.upper()
    if is_dangerous_env(key) or up.endswith(("PATH", "_PROXY")) or up.startswith(("ANDROMEDA_", "NPM_CONFIG_", "UV_")):
        # P33: rutas de búsqueda, proxies y la configuración de la propia app tampoco pueden ser «claves»
        raise ValueError(f"«{key}» controla cómo arrancan los programas y no se puede guardar como clave")
    return key


def set_key(key: str, value: str) -> None:
    _set_key(key, value)
    try:                                                          # ola6-A: el valor recién guardado también se enmascara en cualquier superficie
        from app.security.credentials import remember_live
        remember_live(value)
    except Exception:                                             # noqa: BLE001
        pass


def _set_key(key: str, value: str) -> None:
    """Guarda una clave (solo en el almacén; no se exporta al entorno).

    N3-014: la clave solo se da por guardada si `_stored()` devuelve el valor nuevo. Si el llavero falla y se usa el
    archivo, la copia vieja del llavero se retira ANTES de dar el éxito (y si no se puede, se restaura el archivo y se
    avisa): nunca gana en silencio un valor antiguo."""
    key = validate_key_name(key)
    with _lock:
        if _kr is not None:
            try:
                _kr.set_password(SERVICE, key, value)
                if _kr.get_password(SERVICE, key) != value:
                    raise RuntimeError("lectura distinta")
                _index_write(_index_read() | {key})
                _pending_write(_pending_read() - {key})
                data = _read()
                if data.pop(key, None) is not None:               # no dejar una copia vieja en el archivo
                    _write(data) if data else _path.unlink()
                return
            except Exception as exc:                              # noqa: BLE001 — respaldo: archivo
                logger.warning(f"Escritura en el llavero falló ({type(exc).__name__}); se guarda en el archivo")
        previo = _read()
        data = dict(previo)
        data[key] = value
        _write(data)
        if _kr is not None and key in _index_read():
            if not _kr_remove(key):
                _write(previo) if previo else _path.unlink(missing_ok=True)
                raise RuntimeError("No se pudo sustituir la clave anterior en el llavero; no se ha guardado la nueva")
            _index_write(_index_read() - {key})
        _pending_write(_pending_read() - {key})
        if _stored(key) != value:
            raise RuntimeError("La clave guardada no se puede leer de vuelta")


def delete_key(key: str) -> bool:
    """Borra una clave del almacén. Devuelve si existía.

    N3-015: si el llavero no confirma el borrado se mantiene en el índice y en un journal `pending-delete` (la clave deja
    de resolverse localmente, se reintenta al arrancar y en el siguiente borrado) y se lanza `SecretDeletePending`:
    nunca se informa un borrado definitivo falso. Esto es borrado LOCAL: no revoca la clave en el proveedor remoto ni
    en procesos que ya la heredaron en su entorno."""
    with _lock:
        existed = False
        pend_error = False
        if _kr is not None and (key in _index_read() or key in _pending_read()):
            existed = True
            _pending_write(_pending_read() | {key})               # journal ANTES de tocar el llavero
            if _kr_remove(key):
                _index_write(_index_read() - {key})
                _pending_write(_pending_read() - {key})
            else:
                pend_error = True
        data = _read()
        if data.pop(key, None) is not None:
            existed = True
            _write(data) if data else _path.unlink()
        if pend_error:
            raise SecretDeletePending("El llavero no confirmó el borrado; queda pendiente y se reintentará")
    return existed


def has_key(key: str) -> bool:
    """True si la variable está disponible (guardada o exportada en el entorno)."""
    return bool(get(key))


def resolve_secret(key: str) -> str | None:
    """SEC-03: ÚNICA función para saber el valor de una clave de conector (conectar, comprobar si falta, diagnóstico).
    Orden: almacén, después entorno. El valor resuelto se apunta como «vivo» para que `credentials.scrub` (y con él
    stderr_tail, last_error, diagnóstico y support_report) lo enmascare aunque no tenga forma de token conocida."""
    valor = get(key)
    if valor:
        try:
            from app.security.credentials import remember_live
            remember_live(valor)
        except Exception:                                          # noqa: BLE001
            pass
    return valor


def status(keys: list[str]) -> dict[str, bool]:
    """Qué claves de la lista están configuradas. Nunca devuelve los valores."""
    return {k: has_key(k) for k in keys or []}


def list_configured() -> list[str]:
    """Nombres de las claves guardadas (sin sus valores, que no salen de aquí)."""
    pend = _pending_read()
    return sorted((set(_read().keys()) | (_index_read() if _kr is not None else set())) - pend)
