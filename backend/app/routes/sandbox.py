"""
sandbox.py — Ejecución de fragmentos de código desde la interfaz (bloc de pruebas).

SEC-01 (Plan Maestro v10): el intérprete se lanza DENTRO del aislamiento del sistema operativo que haya en el equipo
(agent/sandbox.py: bubblewrap en Linux, Seatbelt en macOS, AppContainer en Windows), siempre sin red y con un directorio
temporal propio de cada ejecución. Lo que esto garantiza depende de la plataforma y la respuesta lo dice (`sandbox`):

  - bubblewrap / Seatbelt / AppContainer → aislamiento real de archivos y red (`isolated: true`).
  - unshare (Linux sin bubblewrap)       → solo la red; NO es aislamiento de archivos (`isolated: false`).
  - ninguno / objeto Job                  → límite de tiempo y entorno limpio, nada más (`isolated: false`).

Con ANDROMEDA_SANDBOX=required y sin aislamiento real, no se ejecuta: 409 `blocked_by_policy`. Nunca se cae en silencio
a una ejecución sin aislar.

POST /api/sandbox/run     → ejecutar código
POST /api/sandbox/check   → avisos por patrones (orientativo: NO es una garantía de seguridad)
GET  /api/sandbox/langs   → lenguajes soportados
"""

from app.platform_support import paths as _paths
import asyncio
import logging
import os
import subprocess
from app.platform_support.subprocess import silent_run
import tempfile
import time
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

logger = logging.getLogger("andromeda.sandbox")
router = APIRouter()

TIMEOUT_DEFAULT = 30
TIMEOUT_MAX     = 120
MAX_CODE_BYTES  = 200_000      # un fragmento de prueba, no un programa

SUPPORTED_LANGS = {
    "python":     {"ext": ".py",  "cmds": ["python3", "python", "py"]},
    "javascript": {"ext": ".js",  "cmds": ["node"]},
    "typescript": {"ext": ".ts",  "cmds": ["deno", "ts-node", "tsx"]},
    "bash":       {"ext": ".sh",  "cmds": ["bash"]},
    "powershell": {"ext": ".ps1", "cmds": ["pwsh", "powershell"]},
    "ruby":       {"ext": ".rb",  "cmds": ["ruby"]},
    "php":        {"ext": ".php", "cmds": ["php"]},
    "go":         {"ext": ".go",  "cmds": ["go"]},
    "rust":       {"ext": ".rs",  "cmds": ["rust-script"]},
    "lua":        {"ext": ".lua", "cmds": ["lua", "lua5.4", "lua54"]},
    "perl":       {"ext": ".pl",  "cmds": ["perl"]},
    "r":          {"ext": ".R",   "cmds": ["Rscript"]},
}
for _cfg in SUPPORTED_LANGS.values():
    _cfg.update(available=None, cmd=None, path=None, checked=0.0)

# Argumentos por intérprete ({file} = archivo con el código). Listas, no cadenas:
# partir por espacios rompía rutas como "C:\Program Files\nodejs\node.exe".
_ARGS = {
    "deno": ["run", "--quiet", "--allow-read", "{file}"],
    "go": ["run", "{file}"],
    # SEC-02: `-ExecutionPolicy RemoteSigned` como ARGUMENTO de powershell.exe se aplica solo a ESTE proceso (el que ejecuta el
    # archivo temporal del usuario). No cambia la política del usuario ni de la máquina; nunca se cambia la política guardada.
    # Sin él, la política por defecto de Windows (Restricted) impide ejecutar cualquier .ps1, incluido el del propio usuario.
    # v10: se sustituye `Bypass` por `RemoteSigned`: el script local que escribe Andromeda corre, pero un .ps1 descargado
    # (marcado con Zone.Identifier) sigue necesitando firma. Política de grupo (MachinePolicy/UserPolicy) sigue mandando.
    "powershell": ["-NoProfile", "-ExecutionPolicy", "RemoteSigned", "-File", "{file}"],
    "pwsh": ["-NoProfile", "-File", "{file}"],
}
# Cómo comprobar que un intérprete funciona de verdad (no solo que existe).
_VERSION_ARGS = {"go": ["version"], "Rscript": ["--version"], "lua": ["-v"], "lua5.4": ["-v"],
                 "lua54": ["-v"], "powershell": ["-NoProfile", "-Command", "$PSVersionTable.PSVersion"],
                 "pwsh": ["-NoProfile", "-Command", "$PSVersionTable.PSVersion"]}


def _extra_dirs() -> list[str]:
    """Carpetas donde los instaladores dejan los intérpretes y que el PATH de la
    app no siempre incluye (apps de macOS abiertas desde el Finder, o Windows
    antes de reiniciar tras un winget)."""
    import glob
    import sys as _sys
    home = os.path.expanduser("~")
    if _sys.platform.startswith("win"):
        la = os.environ.get("LOCALAPPDATA", os.path.join(home, "AppData", "Local"))
        pf = os.environ.get("ProgramFiles", r"C:\Program Files")
        pats = [os.path.join(la, "Microsoft", "WinGet", "Links"),
                os.path.join(la, "Programs", "Python", "Python3*"),
                os.path.join(la, "Programs", "Python", "Python3*", "Scripts"),
                os.path.join(pf, "nodejs"), os.path.join(pf, "Go", "bin"),
                os.path.join(pf, "R", "R-*", "bin"), os.path.join(pf, "PowerShell", "7"),
                r"C:\Ruby3*\bin", r"C:\Strawberry\perl\bin",
                os.path.join(home, ".deno", "bin"), os.path.join(home, "go", "bin"),
                os.path.join(home, ".cargo", "bin"),
                os.path.join(la, "Microsoft", "WinGet", "Packages", "*PHP*", "")]
    else:
        pats = ["/opt/homebrew/bin", "/usr/local/bin", "/usr/local/go/bin",
                os.path.join(home, ".deno", "bin"), os.path.join(home, ".cargo", "bin"),
                os.path.join(home, ".local", "bin"), os.path.join(home, "go", "bin")]
    dirs = []
    for p in pats:
        dirs += sorted(glob.glob(p), reverse=True) if "*" in p else [p]
    return [d for d in dirs if os.path.isdir(d)]


def _refresh_path() -> None:
    """Actualiza el PATH del proceso con lo que el sistema tiene ahora.

    En Windows se relee del registro: winget cambia el PATH del sistema, pero un
    proceso ya abierto conserva el antiguo y no encontraba lo recién instalado.
    """
    import sys as _sys
    partes = os.environ.get("PATH", "").split(os.pathsep)
    if _sys.platform.startswith("win"):
        try:
            import winreg
            for raiz, clave in ((winreg.HKEY_LOCAL_MACHINE,
                                 r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
                                (winreg.HKEY_CURRENT_USER, "Environment")):
                try:
                    with winreg.OpenKey(raiz, clave) as k:
                        valor = os.path.expandvars(winreg.QueryValueEx(k, "Path")[0])
                        partes += valor.split(os.pathsep)
                except OSError:
                    pass
        except ImportError:
            pass
    partes += _extra_dirs()
    vistos, limpio = set(), []
    for p in partes:
        if p and p not in vistos:
            vistos.add(p)
            limpio.append(p)
    os.environ["PATH"] = os.pathsep.join(limpio)


def _which(cmd: str) -> str | None:
    """Como shutil.which, pero descarta el acceso directo de la Microsoft Store
    (carpeta WindowsApps), que abre la tienda en vez de ejecutar código."""
    import shutil
    from app.platform_support import paths as _paths                          # CORE-01: misma regla que path_search
    ruta = shutil.which(cmd)                                       # el PATH del proceso ya lo amplía _refresh_path()
    if ruta and "windowsapps" in ruta.lower():
        return None
    return ruta or _paths.path_search(cmd)


def _works(path: str, name: str) -> bool:
    """¿El intérprete arranca de verdad? Se ejecuta con --version."""
    args = _VERSION_ARGS.get(name, ["--version"])
    try:
        r = silent_run([path, *args], capture_output=True, timeout=20)
        return r.returncode == 0
    except Exception:                                     # noqa: BLE001
        return False


def _detect_languages(force: bool = False) -> None:
    """Detecta los intérpretes disponibles.

    - Nunca en tiempo de import (un subprocess al importar mató el .exe en Windows).
    - Los positivos se recuerdan; los negativos se reintentan pasados 10 s, así
      que un intérprete instalado aparece sin reiniciar la app.
    - Se guarda la RUTA completa y los argumentos: antes, tras instalar, se
      marcaba "disponible" pero el comando quedaba vacío y no ejecutaba nada.
    """
    _refresh_path()
    ahora = time.monotonic()
    for cfg in SUPPORTED_LANGS.values():
        if not force and cfg["available"] and cfg["path"] and os.path.exists(cfg["path"]):
            continue
        if not force and cfg["available"] is False and ahora - cfg["checked"] < 10:
            continue
        cfg["checked"] = ahora
        cfg["available"], cfg["cmd"], cfg["path"] = False, None, None
        for nombre in cfg["cmds"]:
            ruta = _which(nombre)
            if ruta:
                base = os.path.splitext(os.path.basename(ruta))[0].lower()
                clave = next((k for k in _ARGS if k.lower() == base), None)
                cfg["path"], cfg["available"] = ruta, True
                cfg["cmd"] = [ruta, *(_ARGS[clave] if clave else ["{file}"])]
                break



@router.get("/langs")
async def get_languages(request: Request) -> JSONResponse:
    _detect_languages()
    return JSONResponse(content={
        "languages": [
            {"id": k, "available": v["available"], "ext": v["ext"]}
            for k, v in SUPPORTED_LANGS.items()
        ]
    })


@router.get("/languages")
async def get_languages_alias(request: Request) -> JSONResponse:
    """Alias de /langs (usado por el Codex). Añade con qué gestor se instalaría cada lenguaje que falta."""
    _detect_languages()
    _refresh_path()
    pm = _detect_pkg_manager()
    return JSONResponse(content={
        "package_manager": pm,
        "languages": [
            {"id": k, "available": v["available"], "ext": v["ext"],
             "installable": bool(pm and _INSTALL_MAP.get(k, {}).get(pm)), "url": _INSTALL_MAP.get(k, {}).get("url")}
            for k, v in SUPPORTED_LANGS.items()
        ]
    })


# Mapa lenguaje → paquete por gestor, y URL oficial de respaldo.
_INSTALL_MAP = {
    "python":     {"winget": "Python.Python.3.12", "brew": "python",  "apt": "python3",      "url": "https://www.python.org/downloads/"},
    "javascript": {"winget": "OpenJS.NodeJS",      "brew": "node",    "apt": "nodejs",       "url": "https://nodejs.org/"},
    "typescript": {"winget": "Deno.Deno",          "brew": "deno",    "apt": None,           "url": "https://deno.com/"},
    "ruby":       {"winget": "RubyInstallerTeam.Ruby.3.3", "brew": "ruby", "apt": "ruby",     "url": "https://www.ruby-lang.org/"},
    "php":        {"winget": "PHP.PHP",            "brew": "php",     "apt": "php-cli",      "url": "https://www.php.net/downloads"},
    "go":         {"winget": "GoLang.Go",          "brew": "go",      "apt": "golang",       "url": "https://go.dev/dl/"},
    "lua":        {"winget": "DEVCOM.Lua",         "brew": "lua",     "apt": "lua5.4",       "url": "https://www.lua.org/download.html"},
    "perl":       {"winget": "StrawberryPerl.StrawberryPerl", "brew": "perl", "apt": "perl", "url": "https://www.perl.org/get.html"},
    "r":          {"winget": "RProject.R",         "brew": "r",       "apt": "r-base",       "url": "https://cran.r-project.org/"},
}


def _detect_pkg_manager() -> str | None:
    import shutil
    import sys as _sys
    if _sys.platform.startswith("win"):
        return "winget" if shutil.which("winget") else None
    if _sys.platform == "darwin":
        return "brew" if shutil.which("brew") else None
    return "apt" if shutil.which("apt-get") or shutil.which("apt") else None


def _confirmacion_pendiente(body: dict, cmd: list[str], pm: str, lang: str, url: str) -> JSONResponse | None:
    """SEC-02 (G-011): nada se instala sin que el usuario haya visto el comando EXACTO y lo confirme.
    Primera llamada → `needs_confirmation` + `proposed_command`. La confirmación debe traer `confirm: true` y el comando
    literal idéntico; si trae otro (alterado o cambiado entre medias) → 409 y no se ejecuta nada."""
    import shlex
    mostrado = shlex.join(cmd)
    if body.get("confirm") is True and body.get("command") == mostrado:
        return None
    detalle = {"command": mostrado, "proposed_command": mostrado, "package_manager": pm, "package": cmd[-1] if pm == "brew" else
               (cmd[cmd.index("--id") + 1] if "--id" in cmd else ""), "source": pm, "language": lang, "url": url}
    if body.get("confirm") is True:
        _audita_instalacion(lang, pm, body.get("command"), "rechazado_comando_distinto", ok=False)
        return JSONResponse(status_code=409, content={"error": "El comando confirmado no coincide con el propuesto",
                                                      "error_key": "err.install_command_mismatch", "needs_confirmation": True, **detalle})
    return JSONResponse(content={"needs_confirmation": True, **detalle})


def _audita_instalacion(lang: str, pm: str, comando, resultado: str, *, ok: bool) -> None:
    """SEC-02 paso 4: la instalación queda en la cadena de auditoría (hash encadenado) con el comando literal y el resultado."""
    try:
        from pathlib import Path as _P
        from app.platform_support.audit import AuditLog
        AuditLog(_paths.data_dir(), "install_audit.jsonl").record(
            "instalador", pm, {"command": comando}, 0.0, ok, 0, command=str(comando or "")[:500], language=lang, result=resultado)
    except Exception:                                              # noqa: BLE001 — auditar nunca rompe la instalación
        logger.warning("no se pudo registrar la instalación en auditoría", exc_info=True)


@router.post("/install")
async def install_language(request: Request) -> JSONResponse:
    """Intenta instalar el intérprete de un lenguaje vía el gestor de paquetes
    del sistema (winget/brew/apt). Es best-effort: si no hay gestor o falla,
    devuelve la URL oficial para que el usuario lo instale a mano.

    Nota: tras instalar puede hacer falta reiniciar la app para que el PATH se
    refresque (sobre todo en Windows).
    """
    import asyncio
    body = await request.json()
    lang = (body.get("language") or "").strip().lower()
    info = _INSTALL_MAP.get(lang)
    if not info:
        return JSONResponse(status_code=400, content={"error": "Lenguaje no soportado para autoinstalación"})

    _refresh_path()              # encontrar brew/winget aunque el PATH de la app sea mínimo
    pm = _detect_pkg_manager()
    if not pm or not info.get(pm):
        # Sin gestor de paquetes o paquete no mapeado → indicar URL oficial.
        return JSONResponse(content={
            "success": False, "manual": True, "url": info["url"],
            "message": "Instálalo desde la página oficial y reinicia Andromeda.",
        })

    pkg = info[pm]
    if pm == "winget":
        cmd = ["winget", "install", "-e", "--id", pkg, "--accept-package-agreements", "--accept-source-agreements"]
    elif pm == "brew":
        cmd = ["brew", "install", pkg]
    else:  # apt — S5: Andromeda nunca usa sudo; se explica el comando para que lo ejecute el usuario
        return JSONResponse(content={"success": False, "url": info["url"], "needs_manual": True,
                                     "message": f"Instálalo tú en una terminal: sudo apt-get install -y {pkg}"})
    if (pendiente := _confirmacion_pendiente(body, cmd, pm, lang, info["url"])) is not None:
        return pendiente

    import shlex
    try:
        from app.platform_support.env import build_child_env
        from app.platform_support.subprocess import NO_WINDOW_FLAGS, no_window_startupinfo
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
            env=build_child_env("instalar-runtime", network=True),       # HF121-09: brew/winget ejecutan código de terceros
            creationflags=NO_WINDOW_FLAGS, startupinfo=no_window_startupinfo())
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), timeout=300)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            return JSONResponse(content={"success": False, "url": info["url"],
                                         "message": "La instalación tardó demasiado. Prueba a mano."})
        ok = proc.returncode == 0
        from app.security.log_redaction import sanitize as _sanea
        salida = _sanea(out.decode("utf-8", "replace")[-1200:]) if out else ""
        # winget devuelve distinto de 0 si ya estaba instalado: no es un fallo.
        if not ok and pm == "winget" and "already installed" in salida.lower():
            ok = True
        # Re-detectar (PATH refrescado) y comprobar que el intérprete ARRANCA.
        SUPPORTED_LANGS[lang]["checked"] = 0.0
        _detect_languages(force=True)
        cfg = SUPPORTED_LANGS[lang]
        funciona = bool(cfg["available"] and cfg["path"]
                        and _works(cfg["path"], os.path.splitext(os.path.basename(cfg["path"]))[0]))
        if not funciona:
            cfg["available"] = False
        _audita_instalacion(lang, pm, shlex.join(cmd), "instalado" if ok else "fallo", ok=ok)
        return JSONResponse(content={
            "success": funciona,
            "installed": ok,
            "available_now": funciona,
            # Instalado pero no localizable: en Windows a veces el instalador
            # necesita cerrar sesión o reiniciar la app para completar el PATH.
            "needs_restart": ok and not funciona,
            "path": cfg["path"] if funciona else None,
            "output": salida,
            "url": info["url"],
        })
    except Exception as e:
        return JSONResponse(content={"success": False, "url": info["url"], "message": str(e)})


@router.post("/install-jobs")
async def start_install_job(request: Request) -> JSONResponse:
    """Instala un intérprete en segundo plano y devuelve un trabajo cuyo progreso se consulta con GET /install-jobs/{id}."""
    import asyncio
    from app.core import lang_install as li
    body = await request.json()
    lang = (body.get("language") or "").strip().lower()
    info = _INSTALL_MAP.get(lang)
    if not info:
        return JSONResponse(status_code=400, content={"error": "Lenguaje no soportado para autoinstalación"})
    _detect_languages()
    if SUPPORTED_LANGS.get(lang, {}).get("available"):
        return JSONResponse(content={"already": True, "available_now": True})
    running = li.running_for(lang)
    if running:
        return JSONResponse(content={"job_id": running.id, **running.public()})
    _refresh_path()
    pm = _detect_pkg_manager()
    if not pm or not info.get(pm):
        return JSONResponse(content={"success": False, "manual": True, "url": info["url"],
                                     "message": "No hay un gestor de paquetes compatible: instálalo desde la página oficial y reinicia Andromeda."})
    if pm == "apt":      # Andromeda nunca usa sudo: se explica el comando para que lo ejecute el usuario
        return JSONResponse(content={"success": False, "manual": True, "needs_manual": True, "url": info["url"],
                                     "message": f"Instálalo tú en una terminal: sudo apt-get install -y {info[pm]}"})
    cmd = li.build_command(pm, info[pm])
    if (pendiente := _confirmacion_pendiente(body, cmd, pm, lang, info["url"])) is not None:
        return pendiente
    job = li.new_job(lang, pm, info["url"])

    async def _go() -> None:
        import shlex
        await li.run_job(job, cmd)
        _audita_instalacion(lang, pm, shlex.join(cmd), job.status, ok=job.status == "done")
        if job.status != "done":
            return
        job.stage, job.pct = "verify", 99.0
        SUPPORTED_LANGS[lang]["checked"] = 0.0
        _detect_languages(force=True)
        cfg = SUPPORTED_LANGS[lang]
        ok = bool(cfg["available"] and cfg["path"] and _works(cfg["path"], os.path.splitext(os.path.basename(cfg["path"]))[0]))
        if not ok:
            cfg["available"] = False
        job.available_now, job.path = ok, (cfg["path"] if ok else None)
        job.needs_restart = not ok
        job.stage, job.pct = "done", 100.0
        if not ok:
            job.message = "restart"

    task = asyncio.create_task(_go())
    li.TASKS.add(task); task.add_done_callback(li.TASKS.discard)   # sin esta referencia el recolector podría cancelar la tarea
    return JSONResponse(content={"job_id": job.id, **job.public()})


@router.get("/install-jobs/{job_id}")
async def get_install_job(job_id: str) -> JSONResponse:
    from app.core import lang_install as li
    job = li.JOBS.get(job_id)
    if not job:
        return JSONResponse(status_code=404, content={"error": "trabajo desconocido"})
    return JSONResponse(content=job.public())


@router.delete("/install-jobs/{job_id}")
async def cancel_install_job(job_id: str) -> JSONResponse:
    from app.core import lang_install as li
    job = li.JOBS.get(job_id)
    if not job:
        return JSONResponse(status_code=404, content={"error": "trabajo desconocido"})
    return JSONResponse(content={"cancelled": li.cancel(job)})


def sandbox_state(info=None) -> dict:
    """Qué aislamiento hay de verdad en este equipo, para que la interfaz no prometa otro."""
    from app.execution import sandbox as _sb
    info = info or _sb.detect()
    return {"kind": info.kind, "isolated": info.kind in ("bwrap", "seatbelt", "appcontainer"),
            "network_blocked": bool(info.network_blocked), "detail": info.detail}


@router.get("/state")
async def get_sandbox_state() -> JSONResponse:
    return JSONResponse(content=sandbox_state())


@router.post("/run")
async def run_code(request: Request) -> JSONResponse:
    """
    Ejecuta código dentro del aislamiento disponible en el equipo (ver la cabecera del módulo).

    Body: {"code": "print('hello')", "language": "python", "timeout": 30, "stdin": ""}
    """
    body     = await request.json()
    code     = body.get("code", "")
    language = body.get("language", "python")
    stdin    = body.get("stdin", "")
    timeout  = body.get("timeout", TIMEOUT_DEFAULT)
    # SEC-01 (G-015): entradas validadas → 400, nunca 500 ni un tiempo de espera negativo.
    if not isinstance(code, str) or not isinstance(language, str) or not isinstance(stdin, str):
        return JSONResponse(status_code=400, content={"error": "code, language y stdin deben ser texto", "error_key": "err.invalid_request"})
    if isinstance(timeout, bool) or not isinstance(timeout, int) or not (1 <= timeout <= TIMEOUT_MAX):
        return JSONResponse(status_code=400, content={"error": f"timeout debe ser un entero entre 1 y {TIMEOUT_MAX}",
                                                      "error_key": "err.sandbox_timeout"})
    if len(code.encode("utf-8")) > MAX_CODE_BYTES or len(stdin.encode("utf-8")) > MAX_CODE_BYTES:
        return JSONResponse(status_code=400, content={"error": "el código es demasiado grande", "error_key": "err.sandbox_code_too_large"})
    language = language.lower()

    if not code.strip():
        return JSONResponse(status_code=400, content={"error": "code requerido"})
    from app.security import permissions as _perm
    _dec = _perm.check(_perm.ToolCall("user", "sandbox_run", {"language": language, "code_sha": __import__("hashlib").sha256(code.encode()).hexdigest()},
                                      risk="execute"))
    if _dec.kind == "deny":                              # P6: la política manda también aquí (solo lectura, deny)
        return JSONResponse(status_code=403, content={"error": f"Bloqueado por tus ajustes de seguridad: {_dec.reason}"})

    _detect_languages()
    lang_cfg = SUPPORTED_LANGS.get(language)
    if not lang_cfg:
        return JSONResponse(status_code=400, content={
            "error": f"Lenguaje '{language}' no soportado",
            "supported": list(SUPPORTED_LANGS.keys()),
        })
    if not lang_cfg["available"]:
        return JSONResponse(status_code=503, content={
            "error": f"'{language}' no está disponible: no se encontró ningún intérprete ({', '.join(lang_cfg['cmds'])})"
        })

    # SEC-01 (G-010/G-016): aislamiento del sistema operativo, o un bloqueo explícito. `unshare` (solo red) no cuenta.
    from pathlib import Path as _Path
    from app.execution import sandbox as _sb
    info = await asyncio.to_thread(_sb.detect)                  # DBG-040: sondas fuera del bucle de eventos
    estado = sandbox_state(info)
    if (motivo := _sb.blocked_by_policy(info)):
        return JSONResponse(status_code=409, content={"error": motivo, "error_key": "err.sandbox_blocked", "blocked_by_policy": True,
                                                      "sandbox": estado})

    t_start = time.perf_counter()

    with tempfile.TemporaryDirectory(prefix="andromeda-run-") as tmpdir:     # propio de ESTA ejecución; se borra al terminar
        tmpdir = os.path.realpath(tmpdir)
        code_file = os.path.join(tmpdir, f"code{lang_cfg['ext']}")
        with open(code_file, "w", encoding="utf-8") as f:
            f.write(code)

        cmd = [c.replace("{file}", code_file) for c in lang_cfg["cmd"]]

        try:
            if info.kind == "appcontainer":                 # Windows: el AppContainer lanza el proceso él mismo
                from app.execution import commands as _cmds, winsandbox
                codigo_salida, bruto, expiro = await asyncio.to_thread(winsandbox.run_in_appcontainer, cmd, tmpdir, timeout, _cmds.minimal_env())
                if expiro:
                    raise subprocess.TimeoutExpired(cmd, timeout)
                return JSONResponse(content={
                    "success": codigo_salida == 0, "stdout": bruto.decode("utf-8", "replace")[:10_000], "stderr": "",
                    "exit_code": codigo_salida, "elapsed_ms": round((time.perf_counter() - t_start) * 1000),
                    "language": language, "timed_out": False, "sandbox": estado})
            cmd = _sb.wrap_argv(cmd, _Path(tmpdir), info, network=False, interpreter=lang_cfg["path"])     # sin red SIEMPRE: es un bloc de pruebas
            proc = silent_run(
                cmd,
                capture_output=True,
                text=True,
                timeout=timeout,
                cwd=tmpdir,
                input=stdin or None,
                env=__import__("app.platform_support.env", fromlist=["x"]).build_child_env(   # P51: sin claves del padre
                    "sandbox_run", extra={"PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8"}),
            )
            elapsed = round((time.perf_counter() - t_start) * 1000)
            return JSONResponse(content={
                "success":     proc.returncode == 0,
                "stdout":      proc.stdout[:10_000],
                "stderr":      proc.stderr[:5_000],
                "exit_code":   proc.returncode,
                "elapsed_ms":  elapsed,
                "language":    language,
                "timed_out":   False,
                "sandbox":     estado,
            })
        except subprocess.TimeoutExpired:
            return JSONResponse(content={
                "success":    False,
                "stdout":     "",
                "stderr":     f"Timeout: el código tardó más de {timeout} segundos",
                "exit_code":  -1,
                "elapsed_ms": timeout * 1000,
                "language":   language,
                "timed_out":  True,
                "sandbox":    estado,
            })
        except Exception as exc:
            from app.security.errors import public_error
            return public_error(exc, status=500, context="sandbox")  # CORE-06


@router.post("/check")
async def check_code(request: Request) -> JSONResponse:
    """
    Avisos por patrones antes de ejecutar. Es orientativo: se esquiva con facilidad y NO garantiza nada.
    La protección real es el aislamiento de /run.
    """
    body     = await request.json()
    code     = body.get("code", "")
    language = body.get("language", "python")

    warnings = []
    risk     = "low"

    if language == "python":
        dangerous = [
            ("import os", "Acceso al sistema operativo"),
            ("import subprocess", "Ejecución de subprocesos"),
            ("open(", "Acceso a archivos"),
            ("__import__", "Import dinámico"),
            ("exec(", "Ejecución dinámica de código"),
            ("eval(", "Evaluación dinámica"),
            ("socket", "Acceso a red"),
            ("requests", "Peticiones HTTP"),
            ("shutil.rmtree", "Eliminación de directorios"),
            ("os.remove", "Eliminación de archivos"),
            ("sys.exit", "Salida del proceso"),
        ]
        for pattern, desc in dangerous:
            if pattern in code:
                warnings.append({"pattern": pattern, "description": desc})
                risk = "medium" if risk == "low" else risk

        if any(w["pattern"] in ("__import__", "exec(", "eval(") for w in warnings):
            risk = "high"

    return JSONResponse(content={
        "language": language,
        "risk":     risk,
        "warnings": warnings,
        # SEC-01 (G-012): una lista de subcadenas no puede decir que algo «es seguro». Solo orienta.
        "guarantee": False,
        "note_key": "codex.check_no_guarantee",
        "line_count": len(code.split("\n")),
    })
