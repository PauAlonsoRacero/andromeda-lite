"""Ejecución de CLI dentro de un sandbox — Fase 13 · H4 (07/11/2026).

Capas, en orden (ninguna se puede saltar):
  1. sandbox obligatorio: Seatbelt en macOS, bubblewrap en Linux. Sin él la herramienta NO existe (`available()` → False).
  2. perfil por binario (config/cli_profiles/<id>.yaml): argv sin shell, DENY → ALLOW → ASK (mcp/cli_policy.decide).
  3. entorno depurado: solo `env_allow` del perfil + HOME y un PATH conocido; nada de AWS_SECRET_*, tokens…
  4. archivos: escritura SOLO en una carpeta temporal propia de la llamada; lectura de secretos (~/.ssh, llaveros, ~/.aws…)
     negada salvo los directorios de credenciales que declare el perfil (`creds`), y esos en solo lectura.
  5. red: permitida (las CLI de nube la necesitan), salvo `network: false` en el perfil.
  6. salida: recortada y marcada como contenido externo (no son instrucciones).

Diferencia con run_command (agent/sandbox.py): aquel encierra un comando arbitrario sin red y con escritura en el proyecto;
este ejecuta solo binarios con perfil, con red, sin escribir en el proyecto y leyendo únicamente sus credenciales.
Honestidad: el perfil de Seatbelt se genera y se comprueba en pruebas (texto), y en Linux se ejecuta de verdad con bubblewrap
si está instalado. NO se ha ejecutado en macOS. Comprobación en el Mac: `GET /api/mcp/cli/selftest`.
"""
from __future__ import annotations

import asyncio
import os
import shutil
import sys
import tempfile
from pathlib import Path

from app.execution import sandbox as _sb
from app.mcp import cli_policy

from app.platform_support import timeouts as _to  # noqa: E402
TIMEOUT_S = _to.get("CLI_COMMAND_S")      # CORE-08: mapa único de plazos
MAX_OUTPUT = 12000
def search_path() -> str:
    """PATH ampliado (CORE-01: una sola definición en app/core/paths.py)."""
    from app.platform_support import paths
    return paths.search_path()


def which(binary: str) -> str | None:
    from app.platform_support import paths
    return paths.path_search(binary)


def kind() -> str:
    """Mecanismo que se usará: seatbelt | bwrap | none."""
    if os.environ.get("ANDROMEDA_SANDBOX", "").strip().lower() == "off":
        return "none"                                  # el CLI NUNCA corre sin sandbox, ni con ANDROMEDA_SANDBOX=off
    k = _sb.detect().kind
    return k if k in ("seatbelt", "bwrap") else "none"


def available() -> bool:
    return kind() != "none"


def _creds(profile: dict, home: str) -> list[str]:
    out = []
    for c in profile.get("creds") or []:
        c = str(c).strip().lstrip("/")
        if not c or ".." in Path(c).parts:
            continue
        out.append(home.rstrip("/") + "/" + c)
    return out


def seatbelt_profile(work: Path, profile: dict, *, home: str | None = None) -> str:
    """SBPL: las reglas posteriores ganan. Escribe solo en `work` (+ /dev/null…); lee todo salvo secretos; las credenciales
    del perfil se vuelven a permitir en SOLO LECTURA al final; red abierta salvo `network: false`."""
    casas = _sb.home_forms(home)                        # SEC-01: también $HOME, la de pwd y sus formas resueltas
    w = str(work.resolve())
    L = ["(version 1)", "(allow default)", "(deny file-write*)",
         f"(allow file-write* (subpath {_sb._sb_quote(w)}) (literal \"/dev/null\") (literal \"/dev/tty\") "
         "(literal \"/dev/dtracehelper\"))"]
    for h in casas:
        for s in _sb.SENSITIVE_HOME:
            for ruta in _sb.path_forms(h + '/' + s):
                L.append(f"(deny file-read* file-write* (subpath {_sb._sb_quote(ruta)}))")
    for h in casas:
        for c in _creds(profile, h):
            for ruta in _sb.path_forms(c):
                L.append(f"(allow file-read* (subpath {_sb._sb_quote(ruta)}))")
    if profile.get("network") is False:
        from app.execution import unix_sockets
        L += unix_sockets.sin_red([w])
    return "\n".join(L) + "\n"


def bwrap_args(work: Path, profile: dict, *, home: str | None = None, cwd: Path | None = None) -> list[str]:
    """Linux: sistema en solo lectura, HOME vacío (tmpfs) con las credenciales del perfil montadas en solo lectura,
    `work` como única carpeta escribible, red compartida salvo `network: false`."""
    home = (home if home is not None else str(Path.home())).rstrip("/")
    a = ["bwrap", "--unshare-all", "--die-with-parent", "--new-session"]
    if profile.get("network") is not False:
        a.append("--share-net")
    for d in ("/usr", "/bin", "/sbin", "/lib", "/lib64", "/lib32", "/etc", "/opt"):
        if os.path.islink(d):
            a += ["--symlink", os.readlink(d), d]
        elif os.path.isdir(d):
            a += ["--ro-bind", d, d]
    a += ["--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", "--tmpfs", home]  # nosec B108 — /tmp DENTRO de bwrap (tmpfs), no el del anfitrión
    for c in _creds(profile, home):
        if os.path.exists(c):
            a += ["--ro-bind", c, c]
    a += ["--remount-ro", home]                           # HOME vacío y de solo lectura (como en macOS: no escribe en HOME)
    w = str(work.resolve())
    a += ["--bind", w, w]
    if cwd is not None:                                   # carpeta del proyecto: se lee, no se escribe
        c = str(Path(cwd).resolve())
        a += ["--ro-bind", c, c, "--chdir", c]
    else:
        a += ["--chdir", w]
    a += ["--setenv", "HOME", home, "--setenv", "TMPDIR", w, "--"]
    return a


def build_env(profile: dict, work: Path | None = None) -> dict[str, str]:
    env = cli_policy.scrub_env(dict(os.environ), profile)
    if work is not None:
        env["TMPDIR"] = str(work)
    env["GIT_OPTIONAL_LOCKS"] = "0"                    # git status/log no intentan escribir el índice (el proyecto es de solo lectura)
    env["PATH"] = search_path()
    env.setdefault("HOME", str(Path.home()))           # las CLI buscan sus credenciales en HOME (que el sandbox restringe)
    env.setdefault("LANG", os.environ.get("LANG", "C.UTF-8"))
    return env


def wrap(argv: list[str], work: Path, profile: dict, cwd: Path | None = None) -> list[str]:
    k = kind()
    if k == "seatbelt":                                   # Seatbelt: el proyecto se puede leer (allow default) y no escribir
        return ["/usr/bin/sandbox-exec", "-p", seatbelt_profile(work, profile), *argv]
    if k == "bwrap":
        return [*bwrap_args(work, profile, cwd=cwd), *argv]
    raise RuntimeError("sin sandbox el CLI no se ejecuta")


def profile_for(command: str) -> tuple[str | None, dict | None]:
    argv = cli_policy.parse_argv(command) or []
    if not argv:
        return None, None
    name = Path(argv[0]).name
    for f in sorted(cli_policy.PROFILES_DIR.glob("*.yaml")):
        p = cli_policy.load_profile(f.stem)
        if p and p.get("binary") == name:
            return f.stem, p
    return None, None


def _repo_gate(verdict: str, why: str, prof: dict | None, cwd) -> tuple[str, str]:
    """SA2-02: `git status/diff/log` estaban en ALLOW (sin preguntar), pero la configuración LOCAL del repositorio puede declarar
    programas (fsmonitor, textconv, filtros, diff externo) que git ejecuta dentro del sandbox, con red. Si los hay, se pregunta."""
    if verdict != "allow" or not prof or prof.get("binary") != "git" or cwd is None:
        return verdict, why
    from app.workspace import git as _git
    claves = sorted({k.lower() for k, _ in _git.repo_exec_config(Path(cwd))})
    if not claves:
        return verdict, why
    return "ask", "la configuración de este repositorio hace que git ejecute programas (" + ", ".join(claves[:5])[:200] + \
        "): requiere confirmación del usuario"


def decide(command: str, cwd=None) -> tuple[str, str]:
    _, prof = profile_for(command)
    verdict, why = cli_policy.decide(command, prof, sandbox=available())
    return _repo_gate(verdict, why, prof, cwd)


async def run(command: str, *, approved: bool = False, timeout: float = TIMEOUT_S, cwd: str | Path | None = None) -> dict:
    """{'status': allow|ask|deny|disabled|error, 'reason', 'code', 'output', 'timed_out'}. Con `ask` y sin `approved`
    no se ejecuta nada: quien llama debe pedir confirmación al usuario con el comando literal."""
    pid, prof = profile_for(command)
    verdict, why = cli_policy.decide(command, prof, sandbox=available())
    if verdict in ("deny", "disabled") or (verdict == "ask" and not approved):
        return {"status": verdict, "reason": why, "profile": pid}
    argv = cli_policy.parse_argv(command) or []
    exe = which(argv[0])
    if not exe:
        return {"status": "error", "reason": f"«{argv[0]}» no está instalado", "profile": pid}
    argv = [exe, *argv[1:]]
    work = Path(tempfile.mkdtemp(prefix="andromeda-cli-"))
    run_dir = Path(cwd) if cwd and Path(cwd).is_dir() else None
    try:
        full = wrap(argv, work, prof, run_dir)
        proc = await asyncio.create_subprocess_exec(*full, cwd=str(run_dir or work), env=build_env(prof, work),
                                                    stdin=asyncio.subprocess.DEVNULL,
                                                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
            timed_out = False
        except asyncio.TimeoutError:
            proc.kill()
            out, _ = await proc.communicate()
            timed_out = True
    except (OSError, RuntimeError) as exc:
        return {"status": "error", "reason": str(exc), "profile": pid}
    finally:
        shutil.rmtree(work, ignore_errors=True)
    txt = out.decode("utf-8", "replace")
    if len(txt) > MAX_OUTPUT:
        txt = txt[:MAX_OUTPUT] + f"\n… [salida recortada a {MAX_OUTPUT} caracteres]"
    return {"status": "allow" if verdict == "allow" else "approved", "reason": why, "profile": pid,
            "code": None if timed_out else proc.returncode, "timed_out": timed_out, "output": txt}


async def selftest() -> dict:
    """Comprobación en la máquina real: el sandbox arranca, NO deja escribir en HOME ni leer ~/.ssh y SÍ deja leer las
    credenciales declaradas. Usa /bin/sh dentro del sandbox SOLO para la prueba (nunca se ofrece al modelo)."""
    k = kind()
    if k == "none":
        return {"sandbox": "none", "ok": False, "detail": "sin Seatbelt ni bubblewrap: el CLI queda desactivado"}
    home = str(Path.home())
    prof = {"binary": "sh", "creds": [".aws"], "env_allow": ["PATH", "HOME"]}
    checks = {
        "arranca": "true",
        "no_escribe_en_home": f"! touch {home}/.andromeda_cli_probe 2>/dev/null",
        "no_lee_ssh": f"! ls {home}/.ssh >/dev/null 2>&1 || [ ! -e {home}/.ssh ]",
        "escribe_en_temporal": "touch ./ok",
    }
    res = {}
    for name, script in checks.items():
        work = Path(tempfile.mkdtemp(prefix="andromeda-cli-st-"))
        try:
            p = await asyncio.create_subprocess_exec(*wrap(["/bin/sh", "-c", script], work, prof), cwd=str(work),
                                                     env=build_env(prof), stdout=asyncio.subprocess.PIPE,
                                                     stderr=asyncio.subprocess.STDOUT)
            await asyncio.wait_for(p.communicate(), timeout=15)
            res[name] = p.returncode == 0
        except Exception as exc:                                  # noqa: BLE001
            res[name] = False
            res[name + "_error"] = str(exc)[:200]
        finally:
            shutil.rmtree(work, ignore_errors=True)
    ok = all(v for k2, v in res.items() if not k2.endswith("_error"))
    return {"sandbox": k, "ok": ok, "checks": res, "platform": sys.platform}
