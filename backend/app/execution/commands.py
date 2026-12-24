"""run_command honesto (§4.4): apagado por defecto; sin shell; confirmación por comando; sin presumir de seguro.

Solo se registra si el usuario lo activa. `create_subprocess_exec` (nada de shell), directorio del
proyecto, entorno mínimo, límite de tiempo y de salida. NO hay aislamiento a nivel de sistema operativo
salvo el que ofrezca la plataforma (agent/sandbox.py: bubblewrap, Seatbelt, objeto Job); sin él, el comando
corre con los permisos del usuario y la descripción de la herramienta lo dice.
"""
from __future__ import annotations

import asyncio
import contextlib
import os
import re
import shlex
import time

from app.execution.tools import MAX_STEP_IMAGES, Tool, ToolContext, ToolError, ToolRegistry, VIEWABLE_EXTS, note_output, note_step

from app.platform_support import timeouts as _to  # noqa: E402
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg")
TIMEOUT_S = _to.get("AGENT_COMMAND_S")    # CORE-08: mapa único de plazos
MAX_OUTPUT = 8000
_ENV_KEEP = ("PATH", "HOME", "USERPROFILE", "SYSTEMROOT", "LANG", "TEMP", "TMP", "TMPDIR")
DISCLAIMER = "Este comando se ejecuta con tus permisos, sin aislamiento del sistema operativo (y sin red bloqueada); lo que haga no se puede deshacer."


def disclaimer() -> str:
    """Texto honesto según el aislamiento realmente disponible."""
    from app.execution import sandbox
    info = sandbox.detect()
    if info.kind in ("bwrap", "seatbelt", "appcontainer"):
        return info.detail + " Lo que escriba dentro del proyecto no se puede deshacer."
    if info.kind in ("unshare", "jobobject"):
        return info.detail + " Lo que haga no se puede deshacer."
    return info.detail + " Lo que haga no se puede deshacer."


def minimal_env() -> dict[str, str]:
    from app.platform_support.env import build_child_env
    return build_child_env("run_command", allow=_ENV_KEEP)


def _with_profile(env: dict[str, str], extra: dict | None) -> dict[str, str]:
    """Variables del perfil de entorno de la carpeta (ya validadas: sin secretos ni variables reservadas) y PATH del venv/node del
    proyecto delante. Sin perfil, el entorno mínimo de siempre."""
    add = (extra or {}).get("env_profile_env") or {}
    if not add:
        return env
    out = dict(env)
    out.update({k: str(v) for k, v in add.items() if k != "PATH"})
    if add.get("PATH"):
        out["PATH"] = str(add["PATH"])
    return out


def parse_command(command: str) -> list[str]:
    try:
        argv = shlex.split(command, posix=(os.name != "nt"))
    except ValueError as exc:
        raise ToolError(f"comando mal formado: {exc}") from exc
    if not argv:
        raise ToolError("comando vacío")
    return argv


def kill_tree(proc, job=None) -> None:
    """Mata el proceso y sus descendientes: grupo de procesos en POSIX; Job (si lo hay) o `taskkill /T` en Windows."""
    import signal
    try:
        if os.name != "nt":
            os.killpg(proc.pid, signal.SIGKILL)
        elif job is not None:
            from app.execution import sandbox
            sandbox.close_job(job)
        else:
            import subprocess  # nosec B404
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, timeout=10, check=False)  # nosec B603 B607
    except (ProcessLookupError, PermissionError, OSError):
        pass
    try:
        proc.kill()
    except (ProcessLookupError, OSError):
        pass


CAPTURE_CAP = MAX_OUTPUT * 4            # bytes que se RETIENEN (UTF-8: ≤ 4 bytes por carácter): nunca se acumula toda la salida
DRAIN_LIMIT = 64 * 1024 ** 2            # bytes que se aceptan descartar antes de cortar el comando (evita un productor infinito)
_REAP_S = 5.0                           # espera acotada a que el proceso muera y suelte las tuberías


class _Capture:
    """Salida acotada (N41-003): guarda solo la cabecera; el resto se cuenta y se descarta mientras se DRENA la tubería."""
    __slots__ = ("head", "total", "overflow")

    def __init__(self):
        self.head = bytearray()
        self.total = 0
        self.overflow = False

    def add(self, chunk: bytes) -> None:
        self.total += len(chunk)
        room = CAPTURE_CAP - len(self.head)
        if room > 0:
            self.head += chunk[:room]


async def _read_stdout(proc, cap: _Capture, on_overflow) -> None:
    while True:
        chunk = await proc.stdout.read(65536)
        if not chunk:
            return
        cap.add(chunk)
        if cap.total > DRAIN_LIMIT and not cap.overflow:
            cap.overflow = True
            on_overflow()


async def _feed_stdin(proc, data: bytes) -> None:
    try:
        proc.stdin.write(data)
        await proc.stdin.drain()
    except (BrokenPipeError, ConnectionResetError):         # el hijo terminó sin leerlo todo: no es un error nuestro
        pass
    finally:
        try:
            proc.stdin.close()
        except OSError:
            pass


async def _reap(proc, job) -> None:
    """Mata el árbol y espera (acotado) a que el proceso muera. Se usa al cancelar o ante un fallo tras el spawn."""
    kill_tree(proc, job)
    try:
        await asyncio.wait_for(proc.wait(), timeout=_REAP_S)
    except (asyncio.TimeoutError, ProcessLookupError, OSError):
        pass


def _finish(cap: _Capture, job_note: str | None) -> str:
    txt = bytes(cap.head).decode("utf-8", "replace")
    if len(txt) > MAX_OUTPUT or cap.total > len(cap.head):
        txt = txt[:MAX_OUTPUT] + f"\n… [salida recortada a {MAX_OUTPUT} caracteres]"
    if cap.overflow:
        txt += f"\n… [comando detenido: más de {DRAIN_LIMIT} bytes de salida]"
    if job_note:
        txt += f"\n[aviso: {job_note}]"
    return txt


def egress_plan(info, extra: dict | None, *, skill_net: bool = False) -> dict:
    """AND-70: cableado de `red-limitada` para run_command (y segundo plano). {} si no aplica (interruptor ANDROMEDA_EGRESS_PROXY
    apagado, perfil distinto o no bwrap). Las credenciales salen del broker solo si la sesión las declaró (`extra["egress_grants"]`,
    nunca el modelo) y el pipeline de permisos decidió «allow» (`extra["permission_decision"]`)."""
    if skill_net:
        return {}
    from app.execution import sandbox
    from app.security.credentials import CredentialError
    ex = extra or {}
    try:
        return sandbox.native_egress("run_command", info, specs=ex.get("egress_grants"), decision=ex.get("permission_decision"),
                                     base_env=minimal_env())
    except CredentialError as exc:
        raise ToolError(f"no se pudo entregar la credencial al comando: {exc}") from None
    except ValueError:
        raise ToolError("especificación de credencial no válida") from None


async def run_argv(argv: list[str], cwd, timeout: float = TIMEOUT_S, stdin_data: bytes | None = None,
                   skill_net: bool = False, extra: dict | None = None) -> tuple[int | None, str, bool]:
    """Devuelve (código, salida recortada, expiró). Dentro del aislamiento del SO si lo hay (agent/sandbox.py)."""
    from pathlib import Path

    from app.execution import sandbox
    from app.platform_support.subprocess import NO_WINDOW_FLAGS, no_window_startupinfo
    info = sandbox.detect()
    if (why := sandbox.blocked_by_policy(info)):
        raise ToolError(why)
    perfil_net, why = sandbox.tool_profile_gate("run_command")    # NEW-56: perfil de aislamiento de la herramienta
    if why:
        raise ToolError(why)
    sin_red_perfil = (extra or {}).get("env_profile_net") == "off"          # perfil de entorno «sin red» (code/env_profiles)
    if sin_red_perfil and not skill_net:
        if sandbox.wrap_argv(["x"], Path(cwd), info) == ["x"] or not getattr(info, "network_blocked", True):
            raise ToolError("el perfil de entorno de esta carpeta es «sin red» y este equipo no puede aislar la red del comando: "
                            "no se ejecuta (cambia el perfil en Entornos o ejecútalo tú)")
        perfil_net = False
    if skill_net:
        # NEW-41: con una skill que limita la red activa, el comando va SIN red. El aislamiento del SO no filtra por
        # dominio, así que no se puede dejar pasar solo lo declarado; y sin aislamiento real no se puede garantizar nada.
        if sandbox.wrap_argv(["x"], Path(cwd), info) == ["x"] or not getattr(info, "network_blocked", True):
            raise ToolError("hay una skill activa que limita la red y este equipo no puede aislar la red del comando: "
                            "no se ejecuta (quita la skill del turno o ejecútalo tú)")
        perfil_net = False
    if sandbox.wrap_argv(["x"], Path(cwd), info) != ["x"] and not os.path.isabs(argv[0]):
        import shutil                                   # dentro del aislamiento un programa ausente solo daría «código 1»
        if shutil.which(argv[0], path=minimal_env().get("PATH")) is None:
            raise ToolError(f"no se pudo ejecutar {argv[0]!r}: no está en el PATH")
    if info.kind == "appcontainer":                         # Windows: CreateProcess propio, no asyncio
        if stdin_data is not None:                          # N41-004: el AppContainer no tiene canal de stdin; no se ignora en silencio
            raise ToolError("el AppContainer no admite entrada por stdin: el comando no se ejecuta "
                            "(no se relaja el aislamiento para dársela)")
        from app.execution import winsandbox
        try:
            code, raw, timed_out = await asyncio.to_thread(winsandbox.run_in_appcontainer, argv, str(cwd), timeout, minimal_env())
        except OSError as exc:
            raise ToolError(f"no se pudo ejecutar {argv[0]!r} en el AppContainer: {exc}") from exc
        cap = _Capture()
        cap.add(raw[:CAPTURE_CAP + 1])                      # N41-003: ni siquiera se decodifica lo que sobra
        cap.total = len(raw)
        return (None if timed_out else code), _finish(cap, None), timed_out
    eg = egress_plan(info, extra, skill_net=skill_net) if perfil_net is False else {}          # AND-70 (default OFF)
    argv = sandbox.wrap_argv(argv, Path(cwd), info, network=perfil_net,
                             read_only=sandbox.tool_profile_read_only("run_command"), **(eg.get("kwargs") or {}))    # NEW-56: «solo-lectura»
    kw = {}
    if os.name == "nt":
        kw = {"creationflags": NO_WINDOW_FLAGS, "startupinfo": no_window_startupinfo()}
    else:
        kw = {"start_new_session": True}                    # P72: grupo propio → al cortar se mata TODO el árbol
    try:
        proc = await asyncio.create_subprocess_exec(*argv, cwd=str(cwd), env=_with_profile(eg.get("env") or minimal_env(), extra),
                                                    stdin=asyncio.subprocess.DEVNULL if stdin_data is None else asyncio.subprocess.PIPE,
                                                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, **kw)
    except (FileNotFoundError, PermissionError) as exc:
        raise ToolError(f"no se pudo ejecutar {argv[0]!r}: {exc}") from exc
    # A partir de aquí el proceso es NUESTRO: pase lo que pase (fallo del Job, cancelación, error de lectura) se mata,
    # se espera de forma acotada y el Job se cierra UNA vez (N41-005).
    job = None
    job_note = None
    cap = _Capture()
    timed_out = False
    try:
        if info.kind == "jobobject":                        # N41-016: si el Job no se aplicó, el resultado lo dice
            job, motivo = sandbox.try_apply_job(proc.pid)
            if job is None:
                job_note = "no se pudo aplicar el límite de procesos y memoria (Job)" + (f": {motivo}" if motivo else "") + \
                           "; el comando corrió sin esa contención"

        async def _pump() -> None:
            tareas = [asyncio.ensure_future(_read_stdout(proc, cap, lambda: kill_tree(proc, job)))]
            if stdin_data is not None:
                tareas.append(asyncio.ensure_future(_feed_stdin(proc, stdin_data)))
            try:
                await asyncio.gather(*tareas)
                await proc.wait()
            finally:
                for t in tareas:
                    t.cancel()
                await asyncio.gather(*tareas, return_exceptions=True)
        try:
            await asyncio.wait_for(_pump(), timeout=timeout)
        except asyncio.TimeoutError:
            kill_tree(proc, job)
            timed_out = True
            try:                                            # un nieto que heredó la tubería ya no puede colgarnos
                await asyncio.wait_for(_read_stdout(proc, cap, lambda: None), timeout=_REAP_S)
            except asyncio.TimeoutError:
                pass
            try:
                await asyncio.wait_for(proc.wait(), timeout=_REAP_S)
            except asyncio.TimeoutError:
                pass
    except asyncio.CancelledError:                          # P72: cancelar la ejecución también corta el árbol (kill_tree(proc, job) en _reap)
        await _reap(proc, job)
        raise
    except Exception:
        await _reap(proc, job)
        raise
    finally:
        sandbox.close_job(job)                              # cerrar el Job mata lo que haya dejado el comando (una sola vez)
    return (None if timed_out else proc.returncode), _finish(cap, job_note), timed_out


# ── Evaluación previa del comando (1.3, §4.27 mientras no haya aislamiento del SO) ──────────────────────────────
# NO es un sandbox: una lista no detiene a un comando que se lo proponga. Sirve para (1) bloquear de entrada lo que casi
# nunca es legítimo y (2) enseñar al usuario, en la aprobación, qué tiene de arriesgado el comando concreto.
_BLOCK_BIN = {"sudo", "su", "doas", "runas", "pkexec", "mkfs", "fdisk", "diskpart", "shutdown", "reboot", "halt", "poweroff", "format"}
_NET_BIN = {"curl", "wget", "nc", "ncat", "netcat", "ssh", "scp", "sftp", "ftp", "telnet", "rsync", "invoke-webrequest", "iwr", "certutil", "bitsadmin"}
_INSTALL = {("pip", "install"), ("pip3", "install"), ("npm", "install"), ("npm", "i"), ("npx", ""), ("apt", "install"), ("apt-get", "install"),
            ("brew", "install"), ("winget", "install"), ("choco", "install"), ("cargo", "install"), ("gem", "install"), ("uvx", "")}
_INLINE = {("python", "-c"), ("python3", "-c"), ("node", "-e"), ("sh", "-c"), ("bash", "-c"), ("zsh", "-c"), ("cmd", "/c"), ("cmd.exe", "/c"),
           ("powershell", "-command"), ("powershell", "-enc"), ("powershell", "-encodedcommand"), ("pwsh", "-command"), ("perl", "-e"), ("ruby", "-e")}
_SENSITIVE = re.compile(r"(^|[/\\])(\.ssh|\.aws|\.gnupg|\.kube|\.docker|\.config[/\\]gcloud|id_(rsa|ed25519|ecdsa)|\.env(\..*)?|credentials(\.json)?|\.netrc|\.npmrc|\.pypirc|login\.keychain.*|ntuser\.dat)$", re.I)

# SEC-04: rutas de la lista única (core/sensitive_paths.py): tokens de mcp-remote y de otros asistentes, bases de datos, llaveros…
from app.security.sensitive_paths import text_pattern as _sensitive_text_pattern  # noqa: E402
_SENSITIVE_PATHS = re.compile(_sensitive_text_pattern(), re.I)


def _norm_bin(tok: str) -> str:
    return os.path.basename(tok.replace("\\", "/")).lower().removesuffix(".exe")


def _outside(arg: str) -> bool:
    a = arg.replace("\\", "/")
    return a.startswith(("/", "~")) or ".." in a.split("/") or bool(re.match(r"^[A-Za-z]:", a))


# SA2-04: programas que ejecutan OTRO programa con el resto de la línea. Antes solo se miraba argv[0]: `env sudo …`, `nice rm -rf /`,
# `sh -c "sudo …"` o `find . -exec sudo …` no se bloqueaban (se ofrecían para aprobar como un comando cualquiera).
_WRAPPERS = {"env", "nice", "nohup", "timeout", "xargs", "stdbuf", "time", "command", "exec", "builtin", "chrt", "ionice", "taskset",
             "caffeinate", "setsid", "unbuffer", "watch", "flock", "systemd-run", "start", "busybox", "strace", "ltrace", "gtimeout"}
_SHELLS = {"sh", "bash", "zsh", "dash", "ksh", "fish", "ash", "cmd", "powershell", "pwsh"}
_SHELL_FLAGS = {"-c", "/c", "/k", "-command", "-c-", "-lc", "-ic", "-ec"}
_WRAP_OPT_ARG = {"-n", "-u", "-s", "-k", "-o", "-e", "-i", "-c", "-p", "-l", "-d", "-a", "-E", "-I", "-L", "-P", "-S", "--signal",
                 "--kill-after", "--adjustment", "--unset", "-C", "--chdir", "--max-args", "--max-procs", "--delimiter", "--interval"}
_GIT_EXEC = re.compile(r"^(core\.(sshcommand|pager|editor|fsmonitor|hookspath|askpass)|alias\.|.*\.(helper|program|textconv|command|driver)$|"
                       r"diff\.external|filter\.|uploadpack\.|protocol\.)", re.I)
_SPLIT_OPS = {";", "&&", "||", "|", "&", "\n"}


def _split_line(text: str) -> list[list[str]]:
    """Trocea el texto de un `sh -c` en órdenes (aprox.: ; && || | &). Basta para ver qué programas lanza."""
    try:
        lex = shlex.shlex(text, posix=True, punctuation_chars=";&|")
        lex.whitespace_split = True
        toks = list(lex)
    except ValueError:
        toks = text.replace(";", " ; ").split()
    out, cur = [], []
    for t in toks:
        if t in _SPLIT_OPS or set(t) <= set(";&|"):
            if cur:
                out.append(cur)
            cur = []
        else:
            cur.append(t.lstrip("({").rstrip(")}"))
    if cur:
        out.append(cur)
    return [c for c in out if c and c[0]]


def _inner_commands(argv: list[str]) -> list[list[str]]:
    """Órdenes que `argv` lanzaría por debajo (envoltorios, `sh -c`, `find -exec`)."""
    b, rest = _norm_bin(argv[0]), list(argv[1:])
    if b in _SHELLS:
        for i, x in enumerate(rest):
            if x.lower() in _SHELL_FLAGS and i + 1 < len(rest):
                return _split_line(" ".join(rest[i + 1:]) if b in ("cmd", "powershell", "pwsh") else rest[i + 1])
        return []
    if b == "find":
        out = []
        for i, x in enumerate(rest):
            if x in ("-exec", "-execdir", "-ok", "-okdir"):
                cmd = []
                for y in rest[i + 1:]:
                    if y in (";", "+", "\\;"):
                        break
                    cmd.append(y)
                if cmd:
                    out.append(cmd)
        return out
    if b not in _WRAPPERS:
        return []
    if b == "busybox":
        return [rest] if rest else []
    i = 0
    while i < len(rest):
        x = rest[i]
        if b == "env" and x in ("-S", "--split-string") and i + 1 < len(rest):
            return _split_line(rest[i + 1])
        if b == "env" and "=" in x and not x.startswith("-"):
            i += 1
            continue
        if x.startswith("-"):
            i += 2 if (x in _WRAP_OPT_ARG and "=" not in x) else 1
            continue
        if b in ("timeout", "gtimeout", "flock", "chrt", "taskset") and (re.match(r"^[\d.]+[smhd]?$", x) or b in ("flock", "taskset")):
            i += 1                                       # duración / prioridad / archivo de cierre / máscara de CPU
            if b in ("flock", "taskset"):
                b = "_"
            continue
        return [rest[i:]]
    return []


def assess_command(argv: list[str], _depth: int = 0) -> dict:
    """{'blocked': [motivo], 'warnings': [aviso]}. Si hay motivos de bloqueo, el comando no se ofrece ni para aprobar."""
    blocked: list[str] = []
    warn: list[str] = []
    if _depth < 4:
        for inner in _inner_commands(argv):
            v = assess_command(inner, _depth + 1)
            blocked += [x for x in v["blocked"] if x not in blocked]
            warn += [x for x in v["warnings"] if x not in warn]
    b = _norm_bin(argv[0])
    rest = [x for x in argv[1:]]
    low = [x.lower() for x in rest]
    if b in _BLOCK_BIN or b.startswith("mkfs"):
        blocked.append(f"«{b}» eleva privilegios o altera discos/equipo")
    if b in ("rm", "rmdir", "del", "rd", "remove-item", "ri"):
        recursive = any(x.startswith("-") and ("r" in x.lower() or "f" in x.lower()) or x in ("/s", "/q", "-recurse") for x in low)
        raiz = [x for x in rest if not x.startswith("-") and x not in ("/s", "/q") and (x.replace("\\", "/") in ("/", "~", "*", "/*", "~/", ".") or re.match(r"^[A-Za-z]:[/\\]?$", x) or x.startswith("/") and x.count("/") <= 1)]
        if recursive and raiz:
            blocked.append("borrado recursivo de la raíz, del directorio personal o de todo el directorio actual")
    if b == "dd" and any(x.startswith("of=/dev/") for x in low):
        blocked.append("«dd» escribiendo directamente sobre un dispositivo")
    if b in ("chmod", "chown", "icacls", "takeown") and any(x in ("-r", "/t", "-recurse") for x in low) and any(x in ("/", "~", "c:\\") for x in low):
        blocked.append("cambio de permisos recursivo sobre la raíz")
    if b in _NET_BIN:
        warn.append(f"«{b}» usa la red: puede enviar datos fuera de tu equipo")
    if (b, low[0] if low else "") in _INSTALL or (b, "") in _INSTALL:
        warn.append(f"«{b}» descarga y ejecuta código de terceros")
    if (b, low[0] if low else "") in _INLINE:
        warn.append(f"«{b} {low[0]}» ejecuta código escrito en la propia línea: léelo entero")
    if b == "find" and any(x in ("-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fprintf", "-fls") for x in low):
        warn.append("«find» con -delete/-exec/-ok borra o ejecuta otros programas")
    if b == "git" and any(_GIT_EXEC.match(low[i + 1]) for i, x in enumerate(low[:-1]) if x == "-c") or \
            b == "git" and any(x.startswith(("--upload-pack", "--receive-pack", "--exec-path", "--config-env")) for x in low):
        warn.append("«git» con -c/--upload-pack/--config-env puede ejecutar un programa escrito en la propia línea")   # SA2-04
    if any(_SENSITIVE.search(x.replace("\\", "/")) or _SENSITIVE_PATHS.search(x) for x in rest):   # SEC-04: + lista única
        warn.append("toca un archivo que suele guardar credenciales o claves")
    if any(_outside(x) for x in rest if not x.startswith("-")):
        warn.append("usa rutas fuera de la carpeta del proyecto")
    if any(m in x for x in rest for m in ("|", ">", "<", "&&", ";", "$(", "`")):
        warn.append("no hay shell: «|», «>», «&&» o «;» llegan al programa como texto, no como operadores")
    return {"blocked": list(dict.fromkeys(blocked)), "warnings": list(dict.fromkeys(warn))}


def _truthy(v) -> bool:
    return v is True or str(v).strip().lower() in ("true", "1", "yes", "si", "sí")


def _start_background(ctx: ToolContext, argv: list[str], a: dict) -> str:
    """HAR-A03: arranca y vuelve enseguida con un id; si se declara puerto, espera (acotado) a que escuche."""
    from app.execution import background
    if (ctx.extra or {}).get("skill_net") is not None:
        # NEW-41: un proceso en segundo plano sobrevive al turno y no se puede limitar a los destinos de la skill
        raise ToolError("hay una skill activa que limita la red: no se arrancan procesos en segundo plano en este turno")
    port = a.get("port")
    try:
        port = int(port) if port not in (None, "") else None
    except (TypeError, ValueError):
        raise ToolError("port debe ser un número") from None
    if port is not None and not (1 <= port <= 65535):
        raise ToolError("port fuera de rango")
    from app.execution import sandbox
    aislado_sin_red = bool(getattr(sandbox.detect(), "network_blocked", False))
    p = background.start(argv, ctx.workspace.root, command=str(a["command"]), session=str(ctx.workspace.root), port=port,
                         extra=ctx.extra)
    # Con la red aislada (bubblewrap/unshare) el servidor escucha en SU espacio de red: desde fuera no se llega. Se dice, no se espera 20 s.
    listo = background.wait_ready(p, 2.0 if aislado_sin_red else 20.0) if port else (time.sleep(1.5) or False)
    out, _ = background.read_new(p)
    if not p.alive():
        return f"El comando en segundo plano ya terminó (código {p.proc.poll()}), id {p.id}.\n{out}"
    estado = (f"escuchando en http://127.0.0.1:{port}" if listo else
              (f"aún no escucha en el puerto {port}" if port else "en marcha"))
    if port and aislado_sin_red and not listo:
        estado += ("; el aislamiento actual bloquea la red, así que el puerto no es accesible desde fuera del aislamiento "
                   "(la vista previa no lo verá)")
    return (f"En segundo plano: id {p.id} ({estado}). Lee su salida con command_output(id) y detenlo con command_stop(id); "
            f"sigue vivo entre turnos y se cierra al cerrar la app.\n{out}")


async def _run_cancellable(argv: list[str], ctx: ToolContext):
    """HAR-A08: si el usuario cancela la tarea (`ctx.extra["cancel"]`), el comando se corta ya (cancelar run_argv mata el árbol)
    en vez de seguir vivo hasta su plazo en el hilo que el bucle ya abandonó."""
    flag = (ctx.extra or {}).get("cancel")
    tarea = asyncio.ensure_future(run_argv(argv, ctx.workspace.root,
                                           skill_net=(ctx.extra or {}).get("skill_net") is not None, extra=ctx.extra))
    if flag is None or not hasattr(flag, "is_set"):
        return await tarea
    while not tarea.done():
        if flag.is_set():
            tarea.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await tarea
            raise ToolError("comando cancelado por el usuario; el proceso se ha detenido.")
        await asyncio.wait({tarea}, timeout=0.1)
    return tarea.result()


MAX_COMMAND_FILES = 12
_BUILD_DIRS = frozenset({"build", "dist", "target", "out", "coverage", "htmlcov", "site-packages", "vendor"})


def _note_command_files(ctx: ToolContext, antes: dict, despues: dict) -> None:
    """Documentos, páginas e imágenes que dejó un comando (p. ej. un script de Python que genera un .docx): también llevan tarjeta."""
    hallados = []
    for rel, meta in despues.items():
        partes = rel.split("/")
        if (antes.get(rel) == meta or not meta[1] or partes[-1].rsplit(".", 1)[-1].lower() not in VIEWABLE_EXTS
                or any(p.startswith(".") or p in _BUILD_DIRS for p in partes)):
            continue
        hallados.append((rel in antes, partes[-1], rel, meta[1]))
    for existia, _n, rel, size in sorted(hallados)[:MAX_COMMAND_FILES]:           # los nuevos, primero
        note_output(ctx, rel, size, op="edited" if existia else "created")


def _handler(ctx: ToolContext, a: dict) -> str:
    """CC-03: envuelve la ejecución anotando en el punto del turno lo que el comando cambió fuera del historial (no reversible)."""
    ws = ctx.workspace
    vs, cp = getattr(ws, "versions", None), getattr(ws, "checkpoint", None)
    if not vs or cp is None or not hasattr(vs, "note_shell_effects"):
        return _handler_raw(ctx, a)
    try:
        antes = vs.shell_snapshot()
    except Exception:                                           # nosec B110 — la anotación nunca rompe el comando
        return _handler_raw(ctx, a)
    try:
        return _handler_raw(ctx, a)
    finally:
        try:
            if _truthy(a.get("background")):
                vs.note_external(cp, "", "background", "run_command")
            else:
                despues = vs.shell_snapshot()
                vs.note_shell_effects(cp, antes, despues, "run_command")
                nuevas = [r for r, meta in despues[0].items() if r.lower().endswith(IMAGE_EXTS) and antes[0].get(r) != meta]
                if nuevas and not antes[1]:                     # con la foto previa truncada no se sabe qué es nuevo
                    note_step(images=sorted(nuevas)[:MAX_STEP_IMAGES])
                if not antes[1]:
                    _note_command_files(ctx, antes[0], despues[0])
        except Exception:                                       # nosec B110
            pass


def _handler_raw(ctx: ToolContext, a: dict) -> str:
    argv = parse_command(a["command"])
    if (v := assess_command(argv))["blocked"]:                  # defensa en profundidad: el motor de permisos ya lo niega
        raise ToolError("comando bloqueado: " + "; ".join(v["blocked"]))
    prov = (ctx.extra or {}).get("env_provider")
    if prov and prov != "local":                                # NEW-57: entorno prestado para ESTA llamada (se libera siempre)
        if _truthy(a.get("background")):
            raise ToolError("background no está disponible en un entorno prestado")
        from app.security.netpolicy import policy as _netpolicy
        if (ctx.extra or {}).get("skill_net") or _netpolicy.offline():   # SA3-03: el contenedor tiene red; no se salta NEW-41 ni el modo sin conexión
            raise ToolError(f"el entorno «{prov}» tiene red y hay una skill que la limita o el modo sin conexión está activo: "
                            "no se ejecuta ahí (quita la skill del turno o usa el entorno local)")
        from app.execution.code_env_provider import broker
        from app.code.environments import EnvError
        try:
            r = broker().call(argv, provider=prov, root=ctx.workspace.root, timeout=TIMEOUT_S)
        except EnvError as exc:
            raise ToolError(f"entorno «{prov}» no disponible: {exc.code}") from None
        note_step(exec={"exit": r.get("exit_code"), "timeout": bool(r.get("timeout")), "env": prov})
        if r.get("timeout"):
            return f"El comando superó {TIMEOUT_S}s en «{prov}» y se canceló."
        return f"[{prov}] código de salida {r.get('exit_code')}\n{_compress(argv, r.get('output', ''), r.get('exit_code'), ctx, a)}"
    if _truthy(a.get("background")):
        return _start_background(ctx, argv, a)
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        code, out, to = asyncio.run(_run_cancellable(argv, ctx))
    else:                                          # llamado desde un hilo del bucle (asyncio.to_thread)
        raise ToolError("run_command debe llamarse desde un hilo")
    from app.execution import sandbox
    note_step(exec={"exit": code, "timeout": bool(to), "sandbox": sandbox.detect().kind})
    if to:
        return (f"El comando superó {TIMEOUT_S}s y se canceló. Para servidores o tareas largas usa background: true.\n"
                f"{_compress(argv, out, 1, ctx, a)}")
    return f"código de salida {code}\n{_compress(argv, out, code, ctx, a)}"


def _compress(argv: list[str], out: str, code, ctx: ToolContext, a: dict) -> str:
    """CTX-15D-2: salida compactada para el modelo (filtros tipo rtk); la completa queda archivada y recuperable por id."""
    from app.execution.output_compress import for_model
    return for_model(argv, out or "", code, ctx, raw=_truthy(a.get("raw")))


def _bg_of(ctx: ToolContext, a: dict):
    from app.execution import background
    p = background.get(str(a.get("id", "")).strip())
    if p is None or p.session != str(ctx.workspace.root):        # solo los lanzados en esta carpeta
        raise ToolError(f"no hay ningún comando en segundo plano con id {a.get('id')!r} en esta carpeta")
    return p


def _output_handler(ctx: ToolContext, a: dict) -> str:
    from app.execution import background
    if not str(a.get("id", "")).strip():
        filas = background.listing(str(ctx.workspace.root))
        if not filas:
            return "No hay comandos en segundo plano en esta carpeta."
        return "\n".join(f"{f['id']}: {f['command']} — " + ("vivo" if f["alive"] else f"terminó (código {f['exit_code']})")
                         for f in filas)
    p = _bg_of(ctx, a)
    out, perdidos = background.read_new(p)
    cab = "vivo" if p.alive() else f"terminó (código {p.proc.poll()})"
    if p.port:
        cab += f"; puerto {p.port} " + ("escuchando" if background.port_open(p.port) else "sin escuchar")
    nota = f"\n… [{perdidos} bytes de salida perdidos entre lecturas]" if perdidos else ""
    if out:
        try:
            out = _compress(parse_command(str(p.command)), out, p.proc.poll(), ctx, a)
        except Exception:                                       # nosec B110 — compactar nunca rompe la lectura
            pass
    return f"{p.id} ({p.command}): {cab}{nota}\n{out or '(sin salida nueva)'}"


def _stop_handler(ctx: ToolContext, a: dict) -> str:
    from app.execution import background
    p = _bg_of(ctx, a)
    code_antes = p.proc.poll()
    background.stop(p.id)
    return f"Detenido {p.id} ({p.command})" + (f"; ya había terminado con código {code_antes}" if code_antes is not None else "")


def register_run_command(reg: ToolRegistry) -> None:
    """Activación explícita por el usuario. El motor de permisos siempre pregunta (con el comando literal)."""
    reg.register(Tool("run_command", f"Ejecuta un comando (sin shell) en la carpeta del proyecto. Con background: true no espera "
                      f"(servidores de desarrollo, instalaciones, tests largos). {disclaimer()}",
                      {"type": "object", "properties": {"command": {"type": "string", "description": "Comando literal"},
                                                        "background": {"type": "boolean", "description": "No esperar: devuelve un id"},
                                                        "port": {"type": "integer", "description": "Puerto que abrirá (opcional)"},
                                                        "raw": {"type": "boolean", "description": "Salida sin compactar (por defecto se compacta y la completa queda recuperable)"}},
                       "required": ["command"]}, _handler, category="exec"))
    reg.register(Tool("command_output", "Lee la salida nueva y el estado de un comando en segundo plano (sin id: lista los de esta carpeta).",
                      {"type": "object", "properties": {"id": {"type": "string"}}}, _output_handler,
                      read_only=True, category="exec"))
    reg.register(Tool("command_stop", "Detiene un comando en segundo plano lanzado en esta carpeta (mata su árbol de procesos).",
                      {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]}, _stop_handler,
                      category="exec"))
