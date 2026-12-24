"""code/environments.py — Entornos de Andromeda Code: este ordenador, simuladores (iOS, Android) y máquinas virtuales o
contenedores (macOS, Windows, Linux).

Solo detecta lo que ya está instalado: no instala nada ni descarga imágenes por su cuenta (salvo `docker run`, que tira de
la imagen configurada si falta, y solo cuando el usuario confirma «Arrancar»).

Seguridad: todos los comandos van como lista de argumentos (sin shell) y con tiempo máximo. Lo único que viene de fuera es
el id del entorno, y antes de usarlo se busca en la lista detectada: nunca se interpola texto del usuario en un comando
salvo el de `exec`, que va como argumentos separados detrás de `--` (docker exec / adb shell). `exec` NO es una herramienta
del agente: solo lo lanza la persona desde la interfaz, con `confirm: true` y el token de sesión. Exponerlo al agente con
la misma aprobación que `run_command` (PermissionEngine) queda pendiente.

Ids estables: `local`, `ios:<udid>`, `android:<avd>`, `tart:<vm>`, `utm:<uuid>`, `parallels:<uuid>`, `vbox:<uuid>`,
`docker:linux` / `podman:linux` (contenedor Linux de Andromeda).
"""
from __future__ import annotations

import concurrent.futures
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

TIMEOUT_LIST = 4          # s por herramienta al detectar: la lista no debe bloquear la interfaz
TIMEOUT_ACTION = 30       # s para arrancar/apagar (los arranques largos van en segundo plano)
TIMEOUT_SCREEN = 8        # s para una captura
TIMEOUT_EXEC = 60
CACHE_S = 5.0             # la interfaz pregunta a menudo; no relanzar 8 herramientas cada vez
DETECT_DEADLINE_S = 10    # ENV-MLOPS-06: ningún detector cuelga la lista más que esto (los demás ya están listos)
CACHE_FAIL_S = 2.0        # si un detector venció el plazo, la lista se considera provisional y se reintenta pronto
EXEC_MAX_OUT = 20000
# Contenedor de Andromeda: SIN red, sin montajes, sin privilegios, con tope de memoria/CPU/procesos (ENV-MLOPS-06).
CONTAINER_LIMITS = ("--network", "none", "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--pids-limit", "256",
                    "--memory", "2g", "--cpus", "2", "--read-only",
                    "--tmpfs", "/tmp:rw,size=256m", "--tmpfs", "/work:rw,size=512m")  # nosec B108 — rutas DENTRO del contenedor, no del host
CONTAINER = "andromeda-linux"
IMAGE_ENV = "ANDROMEDA_LINUX_IMAGE"
DEFAULT_IMAGE = "debian:stable-slim"
_SAFE = re.compile(r"^[A-Za-z0-9._:@ -]{1,120}$")

IS_MAC = sys.platform == "darwin"


@dataclass
class Env:
    id: str
    kind: str                       # local | ios | android | macos | windows | linux
    label: str
    available: bool = True
    reason: str = ""                # por qué no está disponible (clave i18n env.reason.*)
    state: str = "stopped"          # stopped | booted | unknown
    detail: str = ""
    backend: str = ""               # simctl | emulator | tart | utm | parallels | vbox | docker | podman | local
    can_screen: bool = False
    can_exec: bool = False
    can_open_url: bool = False      # UI-B: abrir una URL dentro del simulador/emulador
    can_install: bool = False       # UI-B: instalar una app (.app / .apk) de la carpeta de Code
    install: dict = field(default_factory=dict)   # UI-B: cómo instalar lo que falta {pm, pkg, cmd, manual}
    extra: dict = field(default_factory=dict)

    def public(self) -> dict:
        d = asdict(self)
        d.pop("extra", None)
        return d


# AUD-FILES-07: adb, xcrun, docker, VBoxManage… heredaban os.environ COMPLETO (claves de API, token de sesión). Solo pasa la base del
# sistema más lo que estas herramientas necesitan para encontrar su SDK, su motor o su pantalla.
_TOOL_ENV = ("ANDROID_HOME", "ANDROID_SDK_ROOT", "ANDROID_SDK_HOME", "ANDROID_AVD_HOME", "ANDROID_EMULATOR_HOME", "JAVA_HOME",
             "DEVELOPER_DIR", "DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_CONFIG", "DOCKER_CERT_PATH", "DOCKER_TLS_VERIFY",
             "CONTAINER_HOST", "XDG_RUNTIME_DIR", "XDG_CONFIG_HOME", "DISPLAY", "WAYLAND_DISPLAY", "VBOX_USER_HOME",
             "VBOX_MSI_INSTALL_PATH", "VBOX_INSTALL_PATH", "TART_HOME")


def _tool_env() -> dict[str, str]:
    from app.platform_support.env import build_child_env
    return build_child_env("environments", allow=_TOOL_ENV)


def _run(argv: list[str], timeout: float) -> subprocess.CompletedProcess | None:
    """Ejecuta sin shell; None si no existe o tarda demasiado (la detección nunca rompe la lista)."""
    try:
        return subprocess.run(argv, capture_output=True, timeout=timeout, check=False, env=_tool_env())
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return None


def _txt(cp: subprocess.CompletedProcess | None) -> str:
    if cp is None or cp.returncode != 0:
        return ""
    out = cp.stdout
    return out.decode("utf-8", "replace") if isinstance(out, bytes) else str(out or "")


def _which(name: str) -> str | None:
    return shutil.which(name)


def _android_tool(name: str) -> str | None:
    """emulator/adb: en el PATH o dentro de ANDROID_HOME / ANDROID_SDK_ROOT / ~/Library/Android/sdk."""
    p = _which(name)
    if p:
        return p
    raices = [os.environ.get("ANDROID_HOME"), os.environ.get("ANDROID_SDK_ROOT"),
              str(Path.home() / "Library/Android/sdk"), str(Path.home() / "Android/Sdk")]
    sub = {"emulator": "emulator/emulator", "adb": "platform-tools/adb"}[name]
    for r in filter(None, raices):
        c = Path(r) / sub
        if c.is_file() and os.access(c, os.X_OK):
            return str(c)
    return None


# ── detectores ────────────────────────────────────────────────────────────────

def detect_local() -> list[Env]:
    nombre = {"darwin": "macOS", "win32": "Windows"}.get(sys.platform, "Linux")
    return [Env("local", "local", "Este ordenador", detail=nombre, state="booted", backend="local", can_exec=False)]


def detect_ios() -> list[Env]:
    if not IS_MAC:
        return [Env("ios", "ios", "iOS", available=False, reason="mac_only")]
    if not _which("xcrun"):
        return [Env("ios", "ios", "iOS", available=False, reason="need_xcode")]
    cp = _run(["xcrun", "simctl", "list", "-j", "devices", "available"], TIMEOUT_LIST)
    try:
        data = json.loads(_txt(cp) or "{}")
    except ValueError:
        data = {}
    envs: list[Env] = []
    for runtime, devs in (data.get("devices") or {}).items():
        ver = runtime.rsplit(".", 1)[-1].replace("iOS-", "iOS ").replace("-", ".")
        if "iOS" not in ver:
            continue                                   # watchOS/tvOS/visionOS fuera: Pau pidió iOS
        for d in devs or []:
            udid = str(d.get("udid") or "")
            if not re.fullmatch(r"[0-9A-Fa-f-]{36}", udid):
                continue
            booted = d.get("state") == "Booted"
            envs.append(Env(f"ios:{udid}", "ios", str(d.get("name") or "iPhone")[:60], detail=ver,
                            state="booted" if booted else "stopped", backend="simctl", can_screen=True, can_exec=True,
                            can_open_url=True, can_install=True, extra={"udid": udid}))
    if not envs:
        return [Env("ios", "ios", "iOS", available=False, reason="no_simulators")]
    envs.sort(key=lambda e: (e.state != "booted", e.label))
    return envs[:12]


def detect_android() -> list[Env]:
    emu = _android_tool("emulator")
    if not emu:
        return [Env("android", "android", "Android", available=False, reason="need_android_sdk")]
    avds = [a.strip() for a in _txt(_run([emu, "-list-avds"], TIMEOUT_LIST)).splitlines()
            if a.strip() and _SAFE.match(a.strip()) and not a.startswith("INFO")]
    adb = _android_tool("adb")
    serials: list[str] = []
    if adb:
        for line in _txt(_run([adb, "devices"], TIMEOUT_LIST)).splitlines()[1:]:
            parts = line.split()
            if len(parts) >= 2 and parts[1] == "device" and parts[0].startswith("emulator-"):
                serials.append(parts[0])
    if not avds:
        return [Env("android", "android", "Android", available=False, reason="no_avds")]
    envs = []
    for i, avd in enumerate(avds[:12]):
        # Con un solo emulador vivo se asocia al primer AVD; con varios no se adivina (el estado queda «unknown»).
        serial = serials[0] if len(serials) == 1 and len(avds) == 1 else ""
        state = "booted" if serial else ("unknown" if serials else "stopped")
        envs.append(Env(f"android:{avd}", "android", avd.replace("_", " ")[:60], detail="Emulador Android",
                        state=state, backend="emulator", can_screen=bool(adb), can_exec=bool(adb),
                        can_open_url=bool(adb), can_install=bool(adb), extra={"avd": avd, "serial": serial, "adb": adb or "", "emulator": emu}))
    return envs


def _guess_kind(name: str, os_hint: str = "") -> str:
    s = f"{name} {os_hint}".lower()
    if "win" in s:
        return "windows"
    if "mac" in s or "sonoma" in s or "sequoia" in s or "tahoe" in s or "ventura" in s:
        return "macos"
    return "linux"


def detect_vms() -> list[Env]:
    envs: list[Env] = []
    if IS_MAC and _which("tart"):
        cp = _run(["tart", "list", "--format", "json"], TIMEOUT_LIST)
        try:
            for vm in json.loads(_txt(cp) or "[]"):
                name = str(vm.get("Name") or "")
                if not _SAFE.match(name) or vm.get("Source") == "oci":
                    continue
                kind = "linux" if "linux" in str(vm.get("OS", "")).lower() else "macos"
                envs.append(Env(f"tart:{name}", kind, name[:60], detail="tart", backend="tart",
                                state="booted" if str(vm.get("State", "")).lower() == "running" else "stopped",
                                extra={"name": name}))
        except (ValueError, AttributeError, TypeError):
            pass
    if IS_MAC and _which("utmctl"):
        for line in _txt(_run(["utmctl", "list"], TIMEOUT_LIST)).splitlines()[1:]:
            m = re.match(r"^([0-9A-Fa-f-]{36})\s+(\w+)\s+(.+)$", line.strip())
            if m:
                uuid, st, name = m.groups()
                envs.append(Env(f"utm:{uuid}", _guess_kind(name), name.strip()[:60], detail="UTM", backend="utm",
                                state="booted" if st.lower() == "started" else "stopped", extra={"uuid": uuid}))
    if _which("prlctl"):
        try:
            for vm in json.loads(_txt(_run(["prlctl", "list", "-a", "--json"], TIMEOUT_LIST)) or "[]"):
                uuid = str(vm.get("uuid") or "").strip("{}")
                name = str(vm.get("name") or "")
                if re.fullmatch(r"[0-9A-Fa-f-]{36}", uuid):
                    envs.append(Env(f"parallels:{uuid}", _guess_kind(name), name[:60], detail="Parallels",
                                    backend="parallels", state="booted" if vm.get("status") == "running" else "stopped",
                                    can_exec=True, extra={"uuid": uuid}))
        except (ValueError, AttributeError, TypeError):
            pass
    vb = _which("VBoxManage")
    if vb:
        running = set(re.findall(r"\{([0-9a-f-]{36})\}", _txt(_run([vb, "list", "runningvms"], TIMEOUT_LIST))))
        for name, uuid in re.findall(r'^"(.+)" \{([0-9a-f-]{36})\}$', _txt(_run([vb, "list", "vms"], TIMEOUT_LIST)), re.M):
            envs.append(Env(f"vbox:{uuid}", _guess_kind(name), name[:60], detail="VirtualBox", backend="vbox",
                            state="booted" if uuid in running else "stopped", extra={"uuid": uuid, "vbox": vb}))
    return envs


def _engine_name(tool: str) -> str:
    """Qué motor hay detrás de `docker` (OrbStack, Docker Desktop, Colima) para decir cuál abrir."""
    if tool == "podman":
        return "Podman"
    if IS_MAC and (_which("orb") or Path("/Applications/OrbStack.app").is_dir()):
        return "OrbStack"
    if _which("colima"):
        return "Colima"
    return "Docker"


def detect_container() -> list[Env]:
    for tool in ("docker", "podman"):
        exe = _which(tool)
        if not exe:
            continue
        motor = _engine_name(tool)
        # El motor está vivo SOLO si `info` termina bien y responde: `version --format {{.Client...}}` funciona sin daemon, así que
        # antes un Docker Desktop apagado se veía como «contenedor parado» disponible (ENV-MLOPS-06).
        info = _txt(_run([exe, "info", "--format", "{{.ServerVersion}}" if tool == "docker" else "{{.Version.Version}}"], TIMEOUT_LIST))
        if not info.strip():
            # UI-B: el motor está instalado pero parado → «Arrancar» abre el motor (no es «no instalado»)
            return [Env(f"{tool}:linux", "linux", "Linux (contenedor)", available=False, reason="engine_stopped",
                        detail=motor, backend=tool, extra={"exe": exe, "engine": motor})]
        st = _txt(_run([exe, "inspect", "-f", "{{.State.Running}}", CONTAINER], TIMEOUT_LIST)).strip()
        image = os.environ.get(IMAGE_ENV, DEFAULT_IMAGE)
        return [Env(f"{tool}:linux", "linux", "Linux (contenedor)", detail=f"{motor} · {image}", backend=tool,
                    state="booted" if st == "true" else "stopped", can_exec=True, extra={"exe": exe, "image": image})]
    return []


def install_hint(reason: str) -> dict:
    """UI-B: cómo conseguir lo que falta. `pm`+`pkg` → se puede hacer con el asistente de instalación (NEW-50, plan aprobado);
    `cmd`/`manual` → solo se enseña (Xcode viene de la App Store; apt necesita sudo y Andromeda nunca lo usa)."""
    win = sys.platform == "win32"
    if reason == "need_xcode":
        return {"manual": "App Store: Xcode", "cmd": "xcode-select --install"}
    if reason == "no_simulators":
        return {"manual": "Xcode > Settings > Components: iOS"}
    if reason == "need_android_sdk":
        return {"pm": "winget", "pkg": "Google.AndroidStudio"} if win else ({"pm": "brew", "pkg": "android-studio"} if IS_MAC else
                                                                            {"manual": "developer.android.com/studio"})
    if reason == "no_avds":
        return {"manual": "Android Studio > Device Manager"}
    if reason == "need_vm_macos":
        return {"pm": "brew", "pkg": "utm", "cmd": "brew install cirruslabs/cli/tart"} if IS_MAC else {}
    if reason == "need_vm":
        if IS_MAC:
            return {"pm": "brew", "pkg": "utm"}
        return {"pm": "winget", "pkg": "Oracle.VirtualBox"} if win else {"cmd": "sudo apt install virtualbox"}
    if reason == "need_docker_or_vm":
        if IS_MAC:
            return {"pm": "brew", "pkg": "orbstack"}
        return {"pm": "winget", "pkg": "RedHat.Podman"} if win else {"cmd": "sudo apt install podman"}
    return {}


def _placeholders(envs: list[Env]) -> list[Env]:
    """Para que el selector siempre muestre los cinco sistemas: si no hay ninguno de un tipo, una fila no disponible."""
    tipos = {e.kind for e in envs}
    extra = []
    if "macos" not in tipos:
        extra.append(Env("macos", "macos", "macOS (máquina virtual)", available=False,
                         reason="mac_only" if not IS_MAC else "need_vm_macos"))
    if "windows" not in tipos:
        extra.append(Env("windows", "windows", "Windows (máquina virtual)", available=False, reason="need_vm"))
    if "linux" not in tipos:
        extra.append(Env("linux", "linux", "Linux", available=False, reason="need_docker_or_vm"))
    return extra


_CACHE: tuple[float, list[Env], float] | None = None       # (cuándo, lista, validez en s)
_DETECT_LOCK = threading.Lock()                           # una sola detección a la vez: la interfaz la pide a menudo
LAST_TIMINGS: dict[str, float] = {}                       # ms por detector de la última detección (diagnóstico)


def _detectors():
    return (detect_local, detect_ios, detect_android, detect_vms, detect_container)


def _detect_parallel() -> tuple[list[Env], bool]:
    """Los detectores en paralelo (cada uno ya tiene tiempo máximo por herramienta). Devuelve (lista, ¿alguno venció el plazo?)."""
    fns = _detectors()
    resultados: dict[str, list[Env]] = {}
    LAST_TIMINGS.clear()
    parcial = False

    def _uno(fn):
        t0 = time.monotonic()
        try:
            return fn()
        finally:
            LAST_TIMINGS[fn.__name__] = round((time.monotonic() - t0) * 1000, 1)
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=len(fns), thread_name_prefix="env-detect")
    futs = {pool.submit(_uno, fn): fn for fn in fns}
    try:
        hechos, pendientes = concurrent.futures.wait(futs, timeout=DETECT_DEADLINE_S)
        for f in hechos:
            try:
                resultados[futs[f].__name__] = f.result()
            except Exception:                                # noqa: BLE001 — un detector roto no tumba la lista
                continue
        for f in pendientes:
            parcial = True
            nombre = futs[f].__name__.replace("detect_", "")
            resultados[futs[f].__name__] = [Env(nombre, nombre if nombre in ("ios", "android") else "linux", nombre, available=False,
                                                reason="detect_timeout")]
    finally:
        pool.shutdown(wait=False, cancel_futures=True)       # lo que siga colgado muere solo por el tiempo de su subproceso
    envs: list[Env] = []
    for fn in fns:                                            # orden estable
        envs += resultados.get(fn.__name__, [])
    return envs, parcial


def detect_all(force: bool = False) -> list[Env]:
    global _CACHE
    now = time.monotonic()
    if not force and _CACHE and now - _CACHE[0] < _CACHE[2]:
        return _CACHE[1]
    with _DETECT_LOCK:                                        # single-flight: quien espera reutiliza lo que acaba de calcular
        now2 = time.monotonic()
        if not force and _CACHE and now2 - _CACHE[0] < _CACHE[2]:
            return _CACHE[1]
        envs, parcial = _detect_parallel()
        envs += _placeholders(envs)
        for e in envs:
            if not e.available and not e.install:
                e.install = install_hint(e.reason)
            _apply_starting(e)
        _CACHE = (time.monotonic(), envs, CACHE_FAIL_S if parcial else CACHE_S)
        return envs


_STARTING: dict[str, float] = {}      # UI-B: id → cuándo se pidió arrancar (hasta que la detección lo ve encendido)
STARTING_MAX_S = 180


def _apply_starting(e: Env) -> None:
    t0 = _STARTING.get(e.id)
    if t0 is None:
        return
    if e.state == "booted" or time.monotonic() - t0 > STARTING_MAX_S:
        _STARTING.pop(e.id, None)
    elif e.state != "booted":
        e.state = "starting"


def clear_cache() -> None:
    global _CACHE
    _CACHE = None


def find(env_id: str) -> Env | None:
    """El id solo vale si está en la lista detectada (nunca se construye un comando con un id inventado)."""
    for e in detect_all():
        if e.id == env_id:
            return e
    return None


# ── acciones ─────────────────────────────────────────────────────────────────

class EnvError(Exception):
    def __init__(self, code: str, status: int = 409):
        super().__init__(code)
        self.code, self.status = code, status


def _check(cp: subprocess.CompletedProcess | None, code: str) -> None:
    if cp is None or cp.returncode != 0:
        raise EnvError(code, 502)


def _spawn(argv: list[str]) -> None:
    """Arranques que no terminan (emulador, tart run): en segundo plano, desligados de Andromeda."""
    try:
        subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True, env=_tool_env())
    except OSError as exc:
        raise EnvError("start_failed", 502) from exc


def start_engine(env: Env) -> None:
    """UI-B: abre el motor de contenedores parado (OrbStack/Docker Desktop/Colima/Podman machine)."""
    motor = env.extra.get("engine", "")
    if env.backend == "podman":
        _spawn([env.extra.get("exe") or "podman", "machine", "start"])
    elif motor == "Colima":
        _spawn(["colima", "start"])
    elif IS_MAC:
        _check(_run(["open", "-a", motor or "Docker"], TIMEOUT_LIST), "start_failed")
    else:
        raise EnvError("engine_stopped")


def start(env: Env) -> None:
    if not env.available and env.reason == "engine_stopped" and env.backend in ("docker", "podman"):
        start_engine(env)
        _STARTING[env.id] = time.monotonic()
        clear_cache()
        return
    if not env.available:
        raise EnvError(env.reason or "unavailable")
    b, x = env.backend, env.extra
    if b == "local":
        return
    if b == "simctl":
        cp = _run(["xcrun", "simctl", "boot", x["udid"]], TIMEOUT_ACTION)
        if cp is not None and cp.returncode != 0 and b"Booted" not in (cp.stderr or b""):
            raise EnvError("start_failed", 502)
        _run(["open", "-a", "Simulator"], TIMEOUT_LIST)
    elif b == "emulator":
        _spawn([x["emulator"], "-avd", x["avd"]])
    elif b == "tart":
        _spawn(["tart", "run", x["name"]])
    elif b == "utm":
        _check(_run(["utmctl", "start", x["uuid"]], TIMEOUT_ACTION), "start_failed")
    elif b == "parallels":
        _check(_run(["prlctl", "start", x["uuid"]], TIMEOUT_ACTION), "start_failed")
    elif b == "vbox":
        _check(_run([x["vbox"], "startvm", x["uuid"], "--type", "gui"], TIMEOUT_ACTION), "start_failed")
    elif b in ("docker", "podman"):
        exe = x["exe"]
        if _txt(_run([exe, "inspect", "-f", "{{.State.Running}}", CONTAINER], TIMEOUT_LIST)).strip() == "false":
            # Un contenedor creado por una versión anterior tenía red. No se borra (puede tener datos de la persona): se rechaza
            # con un código claro para que lo elimine ella (`docker rm andromeda-linux`) y se cree de nuevo sin red.
            red = _txt(_run([exe, "inspect", "-f", "{{.HostConfig.NetworkMode}}", CONTAINER], TIMEOUT_LIST)).strip()
            if red and red != "none":
                raise EnvError("container_has_network", 409)
            _check(_run([exe, "start", CONTAINER], TIMEOUT_ACTION), "start_failed")
        elif env.state != "booted":
            _check(_run([exe, "run", "-d", "--name", CONTAINER, "--label", "andromeda=1", *CONTAINER_LIMITS, "--workdir", "/work",
                         x["image"], "sleep", "infinity"], 300), "start_failed")
    else:
        raise EnvError("unsupported", 400)
    _STARTING[env.id] = time.monotonic()
    clear_cache()


def stop(env: Env) -> None:
    b, x = env.backend, env.extra
    if b == "local":
        raise EnvError("unsupported", 400)
    if b == "simctl":
        _check(_run(["xcrun", "simctl", "shutdown", x["udid"]], TIMEOUT_ACTION), "stop_failed")
    elif b == "emulator":
        if not x.get("serial"):
            raise EnvError("unknown_serial")
        _check(_run([x["adb"], "-s", x["serial"], "emu", "kill"], TIMEOUT_ACTION), "stop_failed")
    elif b == "tart":
        _check(_run(["tart", "stop", x["name"]], TIMEOUT_ACTION), "stop_failed")
    elif b == "utm":
        _check(_run(["utmctl", "stop", x["uuid"]], TIMEOUT_ACTION), "stop_failed")
    elif b == "parallels":
        _check(_run(["prlctl", "stop", x["uuid"]], TIMEOUT_ACTION), "stop_failed")
    elif b == "vbox":
        _check(_run([x["vbox"], "controlvm", x["uuid"], "acpipowerbutton"], TIMEOUT_ACTION), "stop_failed")
    elif b in ("docker", "podman"):
        _check(_run([x["exe"], "stop", "-t", "3", CONTAINER], TIMEOUT_ACTION), "stop_failed")
    else:
        raise EnvError("unsupported", 400)
    _STARTING.pop(env.id, None)
    clear_cache()


def screen(env: Env) -> bytes:
    """PNG de la pantalla actual. Solo simuladores (las VM tienen su propia ventana)."""
    if env.state != "booted":
        raise EnvError("not_booted")
    if env.backend == "simctl":
        cp = _run(["xcrun", "simctl", "io", env.extra["udid"], "screenshot", "--type=png", "-"], TIMEOUT_SCREEN)
    elif env.backend == "emulator" and env.extra.get("serial"):
        cp = _run([env.extra["adb"], "-s", env.extra["serial"], "exec-out", "screencap", "-p"], TIMEOUT_SCREEN)
    else:
        raise EnvError("no_screen", 404)
    if cp is None or cp.returncode != 0 or not bytes(cp.stdout or b"").startswith(b"\x89PNG"):
        raise EnvError("screen_failed", 502)
    return bytes(cp.stdout)


def exec_argv(env: Env, argv: list[str]) -> list[str]:
    """Comando completo para `exec` (contenedor Linux o emulador Android). El comando del usuario va como argumentos
    separados detrás de los fijos; nunca se pasa por una shell del host."""
    if env.state != "booted":
        raise EnvError("not_booted")
    if env.backend in ("docker", "podman"):
        return [env.extra["exe"], "exec", CONTAINER, "sh", "-c", " ".join(argv)] if len(argv) == 1 else \
            [env.extra["exe"], "exec", CONTAINER, *argv]
    if env.backend == "emulator" and env.extra.get("serial"):
        return [env.extra["adb"], "-s", env.extra["serial"], "shell", *argv]
    if env.backend == "simctl":
        return ["xcrun", "simctl", "spawn", env.extra["udid"], *argv]
    if env.backend == "parallels":
        return ["prlctl", "exec", env.extra["uuid"], *argv]
    raise EnvError("no_exec", 400)


_URL = re.compile(r"^(https?://[^\s\x00]{1,2000}|[a-z][a-z0-9+.-]{1,30}://[^\s\x00]{0,2000})$", re.I)
_BAD_SCHEMES = ("file", "javascript", "data")


def open_url(env: Env, url: str) -> None:
    """UI-B: abre una URL (o un deep link de la app) dentro del simulador/emulador encendido."""
    if env.state != "booted":
        raise EnvError("not_booted")
    if not isinstance(url, str) or not _URL.match(url) or url.split(":", 1)[0].lower() in _BAD_SCHEMES:
        raise EnvError("bad_url", 422)
    if env.backend == "simctl":
        cp = _run(["xcrun", "simctl", "openurl", env.extra["udid"], url], TIMEOUT_ACTION)
    elif env.backend == "emulator" and env.extra.get("serial"):
        cp = _run([env.extra["adb"], "-s", env.extra["serial"], "shell", "am", "start", "-a", "android.intent.action.VIEW",
                   "-d", url], TIMEOUT_ACTION)
    else:
        raise EnvError("no_open_url", 400)
    _check(cp, "open_url_failed")


def install_app(env: Env, app: Path) -> None:
    """UI-B: instala una app ya compilada (.app en iOS, .apk en Android). La ruta ya viene validada dentro de una carpeta de Code."""
    if env.state != "booted":
        raise EnvError("not_booted")
    suf = app.suffix.lower()
    if env.backend == "simctl" and suf == ".app" and app.is_dir():
        cp = _run(["xcrun", "simctl", "install", env.extra["udid"], str(app)], 180)
    elif env.backend == "emulator" and env.extra.get("serial") and suf == ".apk" and app.is_file():
        cp = _run([env.extra["adb"], "-s", env.extra["serial"], "install", "-r", str(app)], 180)
    else:
        raise EnvError("bad_app", 422)
    _check(cp, "install_failed")


def run_exec(env: Env, argv: list[str], timeout: float | None = None) -> dict:
    cmd = exec_argv(env, argv)
    cp = _run(cmd, min(float(timeout or TIMEOUT_EXEC), TIMEOUT_EXEC))
    if cp is None:
        return {"exit_code": None, "output": "", "timeout": True}
    out = (cp.stdout or b"") + (cp.stderr or b"")
    texto = out.decode("utf-8", "replace") if isinstance(out, bytes) else str(out)
    return {"exit_code": cp.returncode, "output": texto[-EXEC_MAX_OUT:], "timeout": False, "truncated": len(texto) > EXEC_MAX_OUT}
