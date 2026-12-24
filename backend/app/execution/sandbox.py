"""Aislamiento a nivel de sistema operativo para run_command (1.3).

Un comando que el usuario aprueba corre con SUS permisos: puede leer ~/.ssh, escribir fuera del proyecto, abrir conexiones.
Esta capa lo encierra, según lo que ofrezca la plataforma, y dice sin adornos qué consigue en cada caso:

  plataforma  mecanismo        escritura                         red        lectura
  Linux       bubblewrap       solo la carpeta del proyecto+tmp  bloqueada  solo /usr, /bin, /lib, /etc y el proyecto
  Linux       unshare (red)    sin restringir                    bloqueada  sin restringir
  macOS       sandbox-exec     proyecto, /tmp                    bloqueada  todo salvo ~/.ssh, ~/.aws, llaveros…
  Windows     AppContainer+Job proyecto (icacls) y sistema       bloqueada  sistema y proyecto
  Windows     Job object       sin restringir                    abierta    sin restringir (si AppContainer no funciona)

Honestidad: en Linux se probó aquí con bubblewrap y unshare reales. El perfil de macOS y el Job object de Windows se generan y
se comprueban en pruebas unitarias (texto del perfil, tamaño de las estructuras), pero NO se han ejecutado en esos sistemas. El AppContainer
(winsandbox.py) se prueba con una API falsa que comprueba el orden de las llamadas; en Windows se autocomprueba al arrancar y, si falla, se usa el Job.
Seatbelt está oficialmente «obsoleto» por Apple aunque sigue funcionando. Nada de esto sustituye a la confirmación por comando.

ANDROMEDA_SANDBOX = auto (por defecto: usa lo que haya; AND-05: si no hay NINGÚN mecanismo, no se ejecuta) | off (opt-in explícito
  para ejecutar en el equipo sin aislamiento, con aviso en el registro) | required (solo bwrap/seatbelt/AppContainer)
ANDROMEDA_SANDBOX_NET = 1 permite red dentro del aislamiento (por defecto, bloqueada)
ANDROMEDA_EGRESS_PROXY = 1 (AND-70, por defecto DESACTIVADO) permite el perfil `red-limitada` en nativo con bubblewrap: el
  proceso sigue SIN red y solo alcanza un proxy local con allowlist y registro (core/egress_proxy.py). macOS/Windows: no cubiertos.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

# SEC-04: la lista vive en core/sensitive_paths.py (única fuente). Se reexporta con el nombre de siempre.
from app.security.sensitive_paths import SENSITIVE_HOME, SENSITIVE_HOME_WRITE  # noqa: E402,F401

JOB_MEMORY_LIMIT = 2 * 1024 ** 3
JOB_PROCESS_LIMIT = 32


class SandboxRootRefused(ValueError):
    """AME-028: la carpeta de trabajo vive dentro de secretos o datos internos; no se construye ningún perfil."""


def _check_root(root, homes=None) -> None:
    from app.security.sensitive_paths import refuse_project_root
    motivo = refuse_project_root(root, homes=homes)
    if motivo:
        raise SandboxRootRefused(f"{motivo}: {root}")


@dataclass(frozen=True)
class SandboxInfo:
    kind: str                 # bwrap | unshare | seatbelt | jobobject | none | off
    available: bool
    writes: str               # project | unrestricted
    network_blocked: bool
    reads: str                # minimal | most | unrestricted
    detail: str               # una frase para mostrar al usuario

    def as_dict(self) -> dict:
        return {"kind": self.kind, "available": self.available, "writes": self.writes,
                "network_blocked": self.network_blocked, "reads": self.reads, "detail": self.detail}


NONE = SandboxInfo("none", False, "unrestricted", False, "unrestricted",
                   "Sin aislamiento del sistema operativo: el comando corre con tus permisos y con red.")


def policy() -> str:
    """auto | off | required. P48: si el usuario o el administrador fijan `sandbox.fail_if_unavailable` (o desactivan el
    sandbox), manda ese ajuste; un `.andromeda/security.json` de proyecto nunca puede aflojarlo."""
    v = os.environ.get("ANDROMEDA_SANDBOX", "auto").strip().lower()
    v = v if v in ("auto", "off", "required") else "auto"
    try:
        from app.platform_support import security_settings
        r = security_settings.load()
        if r.origin.get("sandbox.fail_if_unavailable") in ("usuario", "managed") and r.settings["sandbox"]["fail_if_unavailable"]:
            return "required"
        if "sandbox.enabled" in r.locked and r.settings["sandbox"]["enabled"] and v == "off":
            return "auto"                       # el administrador exige aislamiento: la variable no lo apaga
    except Exception:                           # noqa: BLE001 — sin ajustes legibles, la variable de entorno
        pass
    return v


def network_allowed() -> bool:
    return os.environ.get("ANDROMEDA_SANDBOX_NET", "").strip() in ("1", "true", "yes")


def _probe(argv: list[str]) -> bool:
    try:
        return subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              timeout=8).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


@lru_cache(maxsize=1)
def _detect_platform() -> SandboxInfo:
    if sys.platform.startswith("linux"):
        bw = shutil.which("bwrap")
        if bw and (_probe([bw, "--unshare-all", "--ro-bind", "/usr", "/usr", "--dev", "/dev", "--", "/usr/bin/true"])
                   or _probe([bw, "--unshare-all", "--ro-bind", "/", "/", "--", "true"])):
            return SandboxInfo("bwrap", True, "project", True, "minimal",
                               "Aislado con bubblewrap: solo escribe en la carpeta del proyecto, sin red, sin ver tu carpeta personal.")
        un = shutil.which("unshare")
        if un and _probe([un, *(["-r"] if os.geteuid() != 0 else []), "-n", "true"]):
            return SandboxInfo("unshare", True, "unrestricted", True, "unrestricted",
                               "Solo red bloqueada (unshare). Puede leer y escribir donde tú puedes; instala bubblewrap para aislar archivos.")
        return NONE
    if sys.platform == "darwin":
        se = "/usr/bin/sandbox-exec"
        if os.path.exists(se) and _probe([se, "-p", "(version 1)(allow default)", "/usr/bin/true"]):
            return SandboxInfo("seatbelt", True, "project", True, "most",
                               "Aislado con Seatbelt (sandbox-exec): escribe solo en el proyecto y /tmp, sin red, sin leer ~/.ssh y similares.")
        return NONE
    if os.name == "nt":
        from app.execution import winsandbox
        if winsandbox.detect_works():                    # prueba real en la máquina; si falla, solo el Job
            return SandboxInfo("appcontainer", True, "project", True, "minimal",
                               "Aislado con AppContainer: solo accede a la carpeta del proyecto y a carpetas del sistema, sin red. "
                               "Los programas instalados en tu carpeta de usuario no funcionarán.")
        return SandboxInfo("jobobject", True, "unrestricted", False, "unrestricted",
                           "Solo contención de recursos (objeto Job: máx. procesos y memoria, se cierra con la app). "
                           "No limita archivos ni red.")
    return NONE


def detect() -> SandboxInfo:
    """Lo que realmente se aplicará, según ANDROMEDA_SANDBOX."""
    p = policy()
    if p == "off":
        return SandboxInfo("off", False, "unrestricted", False, "unrestricted",
                           "Aislamiento desactivado por ANDROMEDA_SANDBOX=off: el comando corre con tus permisos y con red.")
    return _detect_platform()


def _reset_cache() -> None:           # para pruebas
    getattr(_detect_platform, "cache_clear", lambda: None)()


# ── Linux: bubblewrap ───────────────────────────────────────────────────────
_SYS_DIRS = ("/usr", "/bin", "/sbin", "/lib", "/lib64", "/lib32", "/etc")
_LINUXBREW = "/home/linuxbrew/.linuxbrew"


def _interpreter_prefixes() -> list[str]:
    """Carpetas del intérprete actual (venv y su Python base) que hay que ver DENTRO de bwrap para que `sys.executable`
    arranque cuando Python no vive en /usr (uv, pyenv, conda en HOME). Solo lectura y solo si son subcarpetas concretas:
    nunca la raíz, ni HOME entero ni un padre de HOME, ni nada que contenga una ruta sensible."""
    import sys
    casa = Path.home().resolve()
    vistos: list[str] = []
    for raw in (sys.prefix, sys.base_prefix):
        try:
            p = Path(raw).resolve()
        except OSError:
            continue
        s = str(p)
        if len(p.parts) < 3 or any(s == d or s.startswith(d + "/") for d in _SYS_DIRS):
            continue
        if p == casa or casa.is_relative_to(p):
            continue
        if p.is_relative_to(casa) and any((casa / x).resolve().is_relative_to(p) for x in SENSITIVE_HOME):
            continue
        if s not in vistos:
            vistos.append(s)
    return vistos


def _interpreter_links(prefs: list[str]) -> list[tuple[str, str]]:
    """Enlaces simbólicos que cruza `sys.executable` hasta su destino y que no caen dentro de lo ya montado: hay que
    recrearlos dentro de bwrap o `execvp` no encuentra el intérprete. Solo los que acaban dentro de `prefs`."""
    import sys
    out: list[tuple[str, str]] = []
    pendientes, vistos = [sys.executable], set()
    while pendientes and len(vistos) < 40:
        cur = pendientes.pop()
        partes = Path(cur).parts
        for i in range(2, len(partes) + 1):
            q = str(Path(*partes[:i]))
            if q in vistos or not os.path.islink(q):
                continue
            vistos.add(q)
            destino = os.readlink(q)
            real = str(Path(q).resolve())
            montado = any(q == x or q.startswith(x + "/") for x in (*prefs, *_SYS_DIRS))
            if not montado and any(real == x or real.startswith(x + "/") for x in prefs):
                out.append((q, destino))
            pendientes.append(str(Path(q).parent / destino) + "/" + "/".join(partes[i:]) if i < len(partes)
                              else str(Path(q).parent / destino))
            break
    return out


def _bwrap_masks(rw_roots: list[str]) -> list[str]:
    """ola6-A: si la carpeta de trabajo (o un extra_rw) CONTIENE la carpeta personal (cwd = HOME o `/`), el `--bind` expondría
    `~/.ssh`, `~/.aws`, el llavero o los datos de Andromeda (runtime.json con el token). Se tapan con tmpfs (carpetas) o
    /dev/null (ficheros) las rutas sensibles que queden DENTRO de lo montado en escritura/lectura. Si el proyecto vive dentro de
    una de ellas no se tapa (dejaría al agente sin poder trabajar), igual que hace seatbelt_profile."""
    for raiz in rw_roots:
        _check_root(raiz)                              # AME-028: rechazar (no exceptuar) proyectos dentro de secretos
    casa = Path.home().resolve()
    objetivos = [casa / x for x in SENSITIVE_HOME]
    try:
        from app.platform_support import paths as _p
        objetivos.append(Path(_p.data_dir()).resolve())
    except Exception:                                  # noqa: BLE001 — sin carpeta de datos resoluble solo se tapa lo de HOME
        pass
    out: list[str] = []
    for raiz in rw_roots:
        r = Path(raiz).resolve()
        for t in objetivos:
            try:
                t = t.resolve()
            except OSError:
                continue
            if t == r or not t.is_relative_to(r) or r.is_relative_to(t):
                continue                               # (r dentro de t solo queda en <datos>/projects/<id>/files, ya validado)
            if t.is_dir():
                a = ["--tmpfs", str(t)]
            elif t.exists():
                a = ["--ro-bind", "/dev/null", str(t)]
            else:
                continue
            if a not in [out[i:i + len(a)] for i in range(0, len(out), len(a))]:
                out += a
    return out


def _interpreter_mount(ruta: str | None) -> list[str]:
    """Montaje de solo lectura del intérprete que se va a lanzar cuando está fuera del sistema (Homebrew, nvm, ~/.local/bin). Sin esto
    la app lo da por instalado y dentro del aislamiento no existe. Solo se ve ese archivo, nunca su carpeta: ~/.local guarda datos
    de la persona. Homebrew es la excepción: su carpeta es solo de programas y los binarios cargan de ahí sus bibliotecas."""
    if not ruta or not os.path.isabs(ruta) or not os.path.isfile(ruta) or any(ruta.startswith(d + "/") for d in _SYS_DIRS):
        return []
    if ruta.startswith(_LINUXBREW + "/"):
        return ["--ro-bind", _LINUXBREW, _LINUXBREW]
    return ["--ro-bind", os.path.realpath(ruta), ruta]


def _bwrap_args(cwd: Path, network: bool, *, read_only: bool = False, extra_rw: list[str] | None = None,
                home: str | None = None, clear_env: bool = True, egress_sock: str | None = None,
                interpreter: str | None = None) -> list[str]:
    # DBG-056: sin capacidades y con entorno limpio (--clearenv va ANTES de cualquier --setenv); solo PATH/HOME/LANG controlados.
    # NEW-56: con `clear_env=False` el llamador YA pasa un entorno sin herencia (perfiles): así las claves que declara el
    # conector llegan por el entorno y no por `--setenv` (que las dejaría en la línea de órdenes, SEC-03).
    a = ["bwrap", "--unshare-all", "--die-with-parent", "--new-session", "--cap-drop", "ALL", *(["--clearenv"] if clear_env else []),
         "--setenv", "PATH", "/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin", "--setenv", "LANG", "C.UTF-8"]
    if network:
        a.append("--share-net")
    for d in _SYS_DIRS:
        if os.path.islink(d):
            a += ["--symlink", os.readlink(d), d]
        elif os.path.isdir(d):
            a += ["--ro-bind", d, d]
    prefs = _interpreter_prefixes()               # Python de uv/pyenv/conda fuera de /usr: solo lectura, sin el resto de HOME
    for pref in prefs:
        a += ["--ro-bind", pref, pref]
    for link, target in _interpreter_links(prefs):  # alias intermedios (p. ej. cpython-3.13-… → cpython-3.13.18-…)
        a += ["--symlink", target, link]
    root = str(cwd.resolve())
    a += ["--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", "--setenv", "HOME", home or "/tmp",  # nosec B108 — ruta DENTRO del sandbox (tmpfs), no el /tmp del anfitrión
          "--ro-bind" if read_only else "--bind", root, root]
    if not any(interpreter == p or (interpreter or "").startswith(p + "/") for p in prefs):
        a += _interpreter_mount(interpreter)
    for x in extra_rw or []:                       # NEW-56: carpeta propia del componente además del proyecto
        a += ["--bind", str(Path(x).resolve()), str(Path(x).resolve())]
    a += _bwrap_masks([root, *[str(Path(x).resolve()) for x in extra_rw or []]])      # ola6-A: HOME/`/` como proyecto no expone lo sensible
    if egress_sock and not network:                # AND-70: único camino de salida = socket unix del proxy + puente (solo stdlib)
        from app.core import egress_proxy as _ep
        a += ["--bind", str(egress_sock), _ep.SANDBOX_SOCK, "--ro-bind", str(_ep.bridge_script()), _ep.SANDBOX_BRIDGE]
    a += ["--chdir", root, "--"]
    return a


# ── macOS: Seatbelt ─────────────────────────────────────────────────────────
def _sb_quote(path: str) -> str:
    if any(ord(c) < 32 for c in path):
        raise ValueError("ruta con caracteres de control")
    return '"' + path.replace("\\", "\\\\").replace('"', '\\"') + '"'


def home_forms(home: str | None = None) -> list[str]:
    """SEC-01: todas las formas de la carpeta personal que hay que negar. Seatbelt compara la ruta REAL (p. ej.
    /private/var/... y no /var/...): negar solo la forma textual dejaba leer ~/.ssh si HOME pasaba por un enlace. Sin
    `home` explícito se niegan a la vez Path.home(), $HOME y la del usuario (pwd): si difieren, negar de más no cuesta y
    negar de menos abre un hueco. Cada forma va tal cual y resuelta; nunca la raíz «/»."""
    if home is not None:
        bases = [home]
    else:
        bases = [str(Path.home()), os.path.expanduser("~")]
        try:
            import pwd
            bases.append(pwd.getpwuid(os.getuid()).pw_dir)
        except (ImportError, KeyError, OSError):    # Windows o usuario sin entrada en passwd
            pass
    out: list[str] = []
    for b in bases:
        for v in (b, os.path.realpath(b)) if b else ():
            v = v.rstrip("/")
            if v and v not in out:
                out.append(v)
    return out


def path_forms(ruta: str) -> list[str]:
    """La ruta tal cual y resuelta (si ~/.ssh es un enlace a otra carpeta, Seatbelt ve el destino)."""
    real = os.path.realpath(ruta).rstrip("/")
    return [ruta] if not real or real == ruta else [ruta, real]


_SB_DENY_EXEC = ("/usr/bin/osascript", "/usr/bin/open", "/bin/launchctl", "/usr/bin/launchctl")


def seatbelt_profile(cwd: Path, *, home: str | None = None, network: bool = False, read_only: bool = False,
                     deny_read: list[str] | None = None, extra_rw: list[str] | None = None) -> str:
    """Perfil SBPL: las reglas posteriores ganan. Escritura solo en el proyecto y temporales; sin red; sin leer secretos.
    NEW-56: `read_only` quita también la escritura en el proyecto, `extra_rw` añade carpetas escribibles (la propia del
    componente) y `deny_read` impide leer las carpetas de OTROS componentes."""
    root = str(cwd.resolve())
    casas = home_forms(home)
    _check_root(root, casas)                           # AME-028: antes, estar dentro de una ruta sensible la dejaba sin negar
    for x in extra_rw or []:
        _check_root(str(Path(x).resolve()), casas)
    escribibles = "" if read_only else f"(subpath {_sb_quote(root)}) "
    escribibles += "".join(f"(subpath {_sb_quote(str(Path(x).resolve()))}) " for x in extra_rw or [])
    L = ["(version 1)", "(allow default)", "(deny file-write*)",
         "(allow file-write* "
         f"{escribibles}(subpath \"/private/tmp\") (subpath \"/private/var/folders\") "
         "(literal \"/dev/null\") (literal \"/dev/tty\") (literal \"/dev/dtracehelper\"))"]
    # DBG-027: con `(allow default)` estos binarios actuarían fuera del proyecto (AppleScript, abrir apps, launchd): no se ejecutan.
    L.append("(deny process-exec " + " ".join(f"(literal {_sb_quote(b)})" for b in _SB_DENY_EXEC) + ")")
    if not network:
        L.append("(deny network*)")
        L.append("(allow network* (local unix))")
    for h in casas:
        for s in SENSITIVE_HOME:
            for ruta in path_forms(h + '/' + s):
                L.append(f"(deny file-read* file-write* (subpath {_sb_quote(ruta)}))")
        for s in SENSITIVE_HOME_WRITE:
            for ruta in path_forms(h + '/' + s):
                L.append(f"(deny file-write* ({'subpath' if s.endswith('LaunchAgents') else 'literal'} {_sb_quote(ruta)}))")
    for x in deny_read or []:
        L.append(f"(deny file-read* file-write* (subpath {_sb_quote(str(Path(x).resolve()))}))")
    return "\n".join(L) + "\n"


# ── Windows: objeto Job ─────────────────────────────────────────────────────
def _job_structs():
    import ctypes as C

    class IO_COUNTERS(C.Structure):
        _fields_ = [(n, C.c_uint64) for n in ("ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                                              "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

    class BASIC(C.Structure):
        _fields_ = [("PerProcessUserTimeLimit", C.c_int64), ("PerJobUserTimeLimit", C.c_int64), ("LimitFlags", C.c_uint32),
                    ("MinimumWorkingSetSize", C.c_size_t), ("MaximumWorkingSetSize", C.c_size_t),
                    ("ActiveProcessLimit", C.c_uint32), ("Affinity", C.c_size_t), ("PriorityClass", C.c_uint32),
                    ("SchedulingClass", C.c_uint32)]

    class EXT(C.Structure):
        _fields_ = [("BasicLimitInformation", BASIC), ("IoInfo", IO_COUNTERS), ("ProcessMemoryLimit", C.c_size_t),
                    ("JobMemoryLimit", C.c_size_t), ("PeakProcessMemoryUsed", C.c_size_t), ("PeakJobMemoryUsed", C.c_size_t)]

    class UI(C.Structure):
        _fields_ = [("UIRestrictionsClass", C.c_uint32)]
    return BASIC, EXT, UI


# banderas de la API de Windows
_LIMIT_ACTIVE_PROCESS, _LIMIT_PROCESS_MEMORY, _LIMIT_KILL_ON_CLOSE, _LIMIT_DIE_ON_EXC = 0x8, 0x100, 0x2000, 0x400
_UI_ALL = 0x1 | 0x2 | 0x4 | 0x8 | 0x10 | 0x20 | 0x40        # handles, ventanas, pantalla, portapapeles, átomos, parámetros…
_JOB_EXT_CLASS, _JOB_UI_CLASS = 9, 4


def job_limit_flags() -> int:
    return _LIMIT_ACTIVE_PROCESS | _LIMIT_PROCESS_MEMORY | _LIMIT_KILL_ON_CLOSE | _LIMIT_DIE_ON_EXC


class JobHandle:
    """Handle de un Job (N41-005/016): se cierra UNA sola vez aunque kill_tree y el `finally` de quien lo creó lo pidan."""
    __slots__ = ("handle", "closed")

    def __init__(self, handle):
        self.handle = handle
        self.closed = False

    def __bool__(self) -> bool:
        return True


def try_apply_job(pid: int, *, _kernel=None) -> tuple[JobHandle | None, str | None]:
    """Mete el proceso en un Job (Windows). Devuelve (handle, None) o (None, motivo): quien llama DEBE informar de la falta
    de contención. Todo handle abierto se cierra en cualquier camino de fallo (N41-016).
    Hay una ventana muy corta entre crear el proceso y asignarlo; no es un límite de seguridad fuerte.
    `_kernel` permite probar la lógica con una API falsa fuera de Windows."""
    if os.name != "nt" and _kernel is None:
        return None, None
    import ctypes as C
    from ctypes import wintypes as W
    k = _kernel or C.WinDLL("kernel32", use_last_error=True)
    k.CreateJobObjectW.restype = W.HANDLE
    k.OpenProcess.restype = W.HANDLE
    _, EXT, UI = _job_structs()
    job = k.CreateJobObjectW(None, None)
    if not job:
        return None, "CreateJobObjectW falló"
    h = None
    try:
        ext = EXT()
        ext.BasicLimitInformation.LimitFlags = job_limit_flags()
        ext.BasicLimitInformation.ActiveProcessLimit = JOB_PROCESS_LIMIT
        ext.ProcessMemoryLimit = JOB_MEMORY_LIMIT
        ui = UI(_UI_ALL)
        if not k.SetInformationJobObject(W.HANDLE(job), _JOB_EXT_CLASS, C.byref(ext), C.sizeof(ext)):
            raise OSError("SetInformationJobObject (límites) falló")
        if not k.SetInformationJobObject(W.HANDLE(job), _JOB_UI_CLASS, C.byref(ui), C.sizeof(ui)):
            raise OSError("SetInformationJobObject (UI) falló")
        h = k.OpenProcess(0x0100 | 0x0001, False, pid)        # PROCESS_SET_QUOTA | PROCESS_TERMINATE
        if not h:
            raise OSError("OpenProcess falló")
        if not k.AssignProcessToJobObject(W.HANDLE(job), W.HANDLE(h)):
            raise OSError("AssignProcessToJobObject falló")
    except Exception as exc:                                  # noqa: BLE001 — cualquier fallo: cerrar lo abierto y decirlo
        k.CloseHandle(W.HANDLE(job))
        return None, str(exc)
    finally:
        if h:
            k.CloseHandle(W.HANDLE(h))
    return JobHandle(job), None


def apply_job(pid: int) -> object | None:
    """Compatibilidad: solo el handle (o None). Para saber POR QUÉ falló, `try_apply_job`."""
    return try_apply_job(pid)[0]


def close_job(job, *, _kernel=None) -> None:
    """Cierra el Job (KILL_ON_JOB_CLOSE: mata a los descendientes que sigan vivos). Idempotente para `JobHandle`."""
    if not job or (os.name != "nt" and _kernel is None):
        return
    if isinstance(job, JobHandle):
        if job.closed:
            return
        job.closed = True
        handle = job.handle
    else:
        handle = job
    import ctypes as C
    from ctypes import wintypes as W
    (_kernel or C.WinDLL("kernel32")).CloseHandle(W.HANDLE(handle))


# ── API ─────────────────────────────────────────────────────────────────────
def wrap_argv(argv: list[str], cwd: Path, info: SandboxInfo | None = None, *, network: bool | None = None,
              read_only: bool = False, deny_read: list[str] | None = None, extra_rw: list[str] | None = None,
              home: str | None = None, clear_env: bool = True, egress_sock: str | None = None,
              bridge_python: str | None = None, interpreter: str | None = None) -> list[str]:
    """argv con el prefijo del aislamiento. Sin mecanismo de prefijo (none/off/jobobject) devuelve argv tal cual.
    `read_only`, `deny_read` y `extra_rw` los usan los perfiles de NEW-56 (por defecto, comportamiento de siempre).
    `interpreter`: ruta del intérprete de `argv` cuando lo ha elegido la app y puede estar fuera del sistema (solo cuenta en bwrap).
    AND-70: `egress_sock` (solo bwrap, sin red) monta el socket del proxy local y lanza `argv` tras el puente interno, que
    fija HTTP(S)_PROXY; el proceso no tiene ninguna interfaz de red. En el resto de backends se ignora (siguen sin red)."""
    info = info or detect()
    net = network_allowed() if network is None else network
    if info.kind == "bwrap":                       # bwrap no expone nada que no se monte: deny_read no hace falta
        pre: list[str] = []
        if egress_sock and not net:
            from app.core import egress_proxy as _ep
            pre = _ep.bridge_prefix(bridge_python)
        return [*_bwrap_args(Path(cwd), net, read_only=read_only, extra_rw=extra_rw, home=home, clear_env=clear_env,
                             egress_sock=egress_sock, interpreter=interpreter), *pre, *argv]
    if info.kind == "unshare":
        return ["unshare", *(["-r"] if os.geteuid() != 0 else []), *([] if net else ["-n"]), *argv]
    if info.kind == "seatbelt":
        return ["/usr/bin/sandbox-exec", "-p", seatbelt_profile(Path(cwd), network=net, read_only=read_only,
                                                               deny_read=deny_read, extra_rw=extra_rw), *argv]
    return list(argv)


def guarantees(info: SandboxInfo | None = None) -> dict:
    """AME-029: garantías de aislamiento por eje (lectura, escritura, red, IPC, procesos, recursos) del mecanismo REAL.
    Sin mecanismo, off o desconocido → todo abierto/desconocido (nunca se presenta como aislado)."""
    from app.execution import isolation
    info = info or detect()
    c = isolation.contract(info.kind if info.available else "none", network_allowed=network_allowed() or not info.network_blocked)
    return {"kind": info.kind, "available": info.available, "read": c["fs_read"], "write": c["fs_write"], "network": c["network"],
            "ipc": c["ipc"], "processes": c["processes"], "resources": c["resources"], "partial": c["partial"] or not info.available}


def require_guarantees(needs: set[str], info: SandboxInfo | None = None) -> str | None:
    """None si el mecanismo da TODAS las garantías pedidas; si no, el motivo. Una tarea que exige `net_strict` (red bloqueada)
    no acepta unshare ni Job de Windows. No hay degradación silenciosa al anfitrión: el llamador debe bloquear con el motivo."""
    from app.execution import isolation
    info = info or detect()
    if not info.available:
        return f"sin aislamiento ({info.kind}): no se garantiza " + ", ".join(sorted(needs))
    c = isolation.contract(info.kind, network_allowed=network_allowed() or not info.network_blocked)
    return isolation.require(c, set(needs))


def describe(info: SandboxInfo | None = None) -> str:
    info = info or detect()
    return info.detail


def tool_egress_domains(tool: str, info: SandboxInfo | None = None) -> list[str] | None:
    """AND-70: dominios permitidos si la herramienta tiene perfil `red-limitada`, ANDROMEDA_EGRESS_PROXY=1 y el aislamiento es
    bubblewrap (único backend cubierto); None en cualquier otro caso (y entonces sigue negándose como antes)."""
    try:
        from app.core import egress_proxy
        if not egress_proxy.enabled():
            return None
        from app.execution import isolation_profiles as iso
        a = iso.get("tool", tool)
        if not a or iso.PROFILES[a["profile"]]["network"] != "allowlist" or not a.get("domains"):
            return None
        return list(a["domains"]) if (info or detect()).kind == "bwrap" else None
    except Exception:                                   # noqa: BLE001 — ante la duda, no se abre nada
        return None


_MASKS = None


def _mask_table():
    """Tabla única de marcadores del proceso (el proxy la consulta; el valor real solo vive en memoria del anfitrión)."""
    global _MASKS
    if _MASKS is None:
        from app.core.credential_mask import MaskTable
        _MASKS = MaskTable()
    return _MASKS


def native_egress(tool: str, info: SandboxInfo | None = None, *, specs=None, decision=None, base_env: dict | None = None,
                  bridge_python: str | None = None) -> dict:
    """AND-70: cableado de `red-limitada` para herramientas nativas que lanzan procesos (run_command, segundo plano).

    Devuelve {} si no aplica (interruptor apagado, perfil distinto, no bwrap): el llamador sigue como siempre. Si aplica:
    {"kwargs": argumentos extra de `wrap_argv` (egress_sock, bridge_python, clear_env), "env": entorno del proceso (el mínimo
    de `base_env` + SOLO las variables validadas de las credenciales emitidas; nunca os.environ), "domains", "grants"}.
    Las credenciales (`specs`: [{ref, host, kind, env_name?, ttl?}]) solo se emiten con `decision` «allow» del pipeline de
    permisos y se entregan por el entorno del proceso con `clear_env=False` (no por `--setenv`: no quedan en argv, SEC-03)."""
    info = info or detect()
    doms = tool_egress_domains(tool, info)
    if doms is None:
        return {}
    from app.core import egress_proxy as ep
    audit = None
    try:
        from app.platform_support.audit import AuditLog
        from app.platform_support.paths import data_dir
        audit = AuditLog(data_dir(), "egress_audit.jsonl")
    except Exception:                                   # noqa: BLE001 — sin registro de auditoría el proxy sigue (registro en memoria)
        pass
    mask_specs, table = [], None
    if not specs:                                       # CC-19: marcadores en lugar de valores (solo HTTP simple; HTTPS sigue como antes)
        try:
            from app.core import credential_mask as cm
            from app.platform_support.paths import data_dir as _dd
            mask_specs = cm.load_specs(_dd())
            if mask_specs:
                table = _mask_table()
        except Exception:                               # noqa: BLE001 — configuración ilegible: sin enmascarado, nunca con valores nuevos
            mask_specs, table = [], None
    prox = ep.ensure_proxy(f"tool:{tool}", doms, audit_log=audit)
    if table is not None and getattr(prox, "masks", None) is None:
        prox.masks = table
    out: dict = {"kwargs": {"egress_sock": prox.sock_path, "bridge_python": bridge_python}, "env": None, "domains": doms, "grants": []}
    grants = ep.build_grants(specs, decision, doms) if specs else (ep.build_grants(mask_specs, decision, doms, masks=table) if mask_specs else [])
    if grants:
        keep = ("PATH", "HOME", "LANG")
        out["env"] = {**{k: v for k, v in (base_env or {}).items() if k in keep}, **ep.grant_env(grants, doms)}
        out["kwargs"]["clear_env"] = False
        out["grants"] = [g.summary() for g in grants]
    return out


def tool_profile_gate(tool: str) -> tuple[bool | None, str | None]:
    """NEW-56: (red forzada por el perfil de la herramienta o None, motivo para NO ejecutar o None)."""
    try:
        if tool_egress_domains(tool) is not None:       # AND-70: red-limitada con proxy local (bwrap): sin red propia, no se niega
            return False, None
        from app.execution import isolation_profiles as iso
        return iso.tool_network(tool), iso.tool_requires_sandbox(tool)
    except Exception:                                   # noqa: BLE001 — almacén ilegible: falla cerrado
        return False, "no se pudo leer el perfil de aislamiento de la herramienta"


def tool_profile_read_only(tool: str) -> bool:
    """NEW-56: True si el perfil de la herramienta es «solo-lectura» (la carpeta del proyecto se monta sin escritura)."""
    try:
        from app.execution import isolation_profiles as iso
        a = iso.get("tool", tool)
    except Exception:                                   # noqa: BLE001 — almacén ilegible: falla cerrado (solo lectura)
        return True
    return bool(a) and not iso.PROFILES[a["profile"]]["own_write"]


_OFF_WARNED = False
_PARTIAL_WARNED = False
PARTIAL_KINDS = ("unshare", "jobobject")      # sin restricción de archivos (y el Job, además con red abierta)


def partial_allowed() -> bool:
    return os.environ.get("ANDROMEDA_SANDBOX_ALLOW_PARTIAL", "").strip() in ("1", "true", "yes")


def blocked_by_policy(info: SandboxInfo | None = None) -> str | None:
    """AND-05: FALLA CERRADO. Devuelve el motivo para NO ejecutar, o None si se puede.

    · `off` (ANDROMEDA_SANDBOX=off): único camino a ejecutar en el anfitrión sin aislamiento; es opt-in explícito y deja
      un aviso en el registro (una vez por proceso).
    · `required`: exige aislamiento real de archivos y red (bwrap, seatbelt o AppContainer).
    · `auto` (por defecto): sin ningún mecanismo (`none`) NO se ejecuta; ya no se cae al anfitrión en silencio. Un
      mecanismo parcial (unshare = solo red, Job de Windows = solo recursos, sin restringir archivos y con red abierta)
      tampoco cuenta como aislamiento suficiente: falla cerrado salvo opt-in explícito `ANDROMEDA_SANDBOX_ALLOW_PARTIAL=1`
      (que deja un aviso en el registro; la tarjeta de aprobación muestra `detail`)."""
    global _OFF_WARNED
    info = info or detect()
    pol = policy()
    if pol == "off":
        if not _OFF_WARNED:
            _OFF_WARNED = True
            import logging
            logging.getLogger(__name__).warning("ANDROMEDA_SANDBOX=off: los comandos corren en el equipo sin aislamiento (opt-in explícito)")
        return None
    if pol == "required" and info.kind not in ("bwrap", "seatbelt", "appcontainer"):
        return "ANDROMEDA_SANDBOX=required y no hay aislamiento disponible (instala bubblewrap en Linux; Seatbelt en macOS; AppContainer en Windows)"
    if info.kind in ("none", "") or (not info.available and info.kind != "off"):
        return ("Tu configuración exige aislamiento y este equipo no lo tiene: no se ha ejecutado nada. "
                "Instala bubblewrap (Linux) o usa un sistema con Seatbelt/AppContainer; para ejecutar sin aislamiento "
                "debes aceptarlo de forma explícita con ANDROMEDA_SANDBOX=off")
    if info.kind in PARTIAL_KINDS and not partial_allowed():
        return ("Este equipo solo ofrece aislamiento parcial (" + info.detail + ") y no se ha ejecutado nada. "
                "Instala bubblewrap (Linux) o usa Seatbelt/AppContainer; para aceptar el aislamiento parcial "
                "debes confirmarlo de forma explícita con ANDROMEDA_SANDBOX_ALLOW_PARTIAL=1")
    if info.kind in PARTIAL_KINDS:
        global _PARTIAL_WARNED
        if not _PARTIAL_WARNED:
            _PARTIAL_WARNED = True
            import logging
            logging.getLogger(__name__).warning("ANDROMEDA_SANDBOX_ALLOW_PARTIAL=1: aislamiento parcial (%s) aceptado de forma explícita", info.kind)
    return None
