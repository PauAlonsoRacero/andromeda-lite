"""
runtime_installer.py — Instalación automática de los runtimes que MCP necesita.

Andromeda promete ser plug and play, pero los servidores MCP dependen de
runtimes externos: `npx` (Node.js) para los servidores en JavaScript y `uvx`
(uv) para los de Python. Si faltan, el usuario ve "sin conectar" y se queda
atascado en instrucciones de terminal, que es justo lo contrario de plug and
play.

Este módulo detecta qué falta y PROPONE el comando exacto para instalarlo.

F47 (la guía de MCP exige mostrar el comando literal y pedir consentimiento):
nada se ejecuta sin que el usuario vea y confirme ese comando. Ya no se
descargan ni ejecutan scripts remotos por tubería: se usa pip (--user),
Homebrew o winget, que verifican su propio origen.

  • uv: se propone `pip install --user uv` (o brew/winget).
  • Node: no se automatiza; se devuelve una instrucción copiable.
"""
from __future__ import annotations

import asyncio
import logging
import os
import shutil
import sys

logger = logging.getLogger("andromeda.mcp.installer")

def search_path() -> str:
    """PATH ampliado para buscar y ejecutar herramientas externas (CORE-01: definido en app/core/paths.py)."""
    from app.platform_support import paths
    return paths.search_path()


def ensure_path_in_environ() -> None:
    """Añade las rutas habituales al PATH del proceso.

    Sin esto, una herramienta recién instalada en ~/.local/bin no se encuentra
    hasta reiniciar la app.
    """
    os.environ["PATH"] = search_path()


def which(tool: str) -> str | None:
    from app.platform_support import paths
    return paths.path_search(tool)


def runtime_for_command(command: list[str]) -> str | None:
    """Qué runtime necesita un comando de servidor MCP: 'node', 'uv' o None."""
    if not command:
        return None
    exe = os.path.basename(str(command[0])).lower()
    if exe.startswith("npx"):
        return "node"
    if exe.startswith("uvx") or exe.startswith("uv"):
        return "uv"
    return None


def is_available(runtime: str) -> bool:
    """True si el runtime está instalado y accesible."""
    if runtime == "node":
        return which("npx") is not None
    if runtime == "uv":
        return which("uvx") is not None
    return False        # runtime desconocido: nunca "disponible"


async def _run(cmd: list[str], timeout: float = 240.0) -> tuple[bool, str]:
    """Ejecuta un comando y devuelve (éxito, salida combinada)."""
    try:
        # PyInstaller inyecta variables (_MEIPASS, LD_LIBRARY_PATH…) que apuntan
        # a las librerías embebidas del bundle. Si se heredan, los procesos hijo
        # cargan las librerías equivocadas o se comportan de forma extraña.
        from app.platform_support.env import build_child_env
        env = build_child_env("runtime_installer", network=True, extra={"PATH": search_path()})   # P51
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            stdin=asyncio.subprocess.DEVNULL,
            env=env,
        )
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        text = (out or b"").decode("utf-8", "replace").strip()
        return proc.returncode == 0, text[-800:]
    except asyncio.TimeoutError:
        return False, "La instalación tardó demasiado y se canceló."
    except FileNotFoundError:
        return False, f"No se encontró el comando: {cmd[0]}"
    except Exception as exc:                              # noqa: BLE001
        return False, f"{type(exc).__name__}: {exc}"


def _real_python() -> str | None:
    """Ruta a un intérprete de Python de verdad, o None si no hay ninguno.

    CRÍTICO en apps empaquetadas: bajo PyInstaller `sys.executable` apunta al
    binario de Andromeda, no a Python. Llamarlo con `-m pip` no instala nada:
    ARRANCA OTRA COPIA DE LA APLICACIÓN. Por eso aquí se busca un Python del
    sistema y se descarta explícitamente el ejecutable congelado.
    """
    frozen = getattr(sys, "frozen", False)
    if not frozen:
        return sys.executable
    for name in ("python3", "python"):
        found = which(name)
        # Un python que resuelva al propio bundle no sirve.
        if found and "Andromeda" not in found and "andromeda" not in found:
            return found
    return None


def proposed_install(runtime: str) -> dict | None:
    """Comando EXACTO que se ejecutaría para instalar `runtime`, o None.

    Devuelve {"argv": [...], "display": "..."}: `display` es lo que ve y confirma
    el usuario, y el servidor lo recompara antes de ejecutar `argv`.
    """
    import shlex
    if runtime != "uv":
        return None
    argv: list[str] | None = None
    py = _real_python()
    if py:
        argv = [py, "-m", "pip", "install", "--user", "uv"]
    elif sys.platform == "darwin" and which("brew"):
        argv = [which("brew") or "brew", "install", "uv"]
    elif sys.platform == "win32" and which("winget"):
        argv = ["winget", "install", "--id", "astral-sh.uv", "-e"]
    if not argv:
        return None
    return {"argv": argv, "display": " ".join(shlex.quote(a) for a in argv)}


def _manual_hint_uv() -> str:
    if sys.platform == "darwin":
        manual = "brew install uv"
    elif sys.platform == "win32":
        manual = "winget install astral-sh.uv"
    else:
        manual = "pip install --user uv"
    return f"No hay una forma automática de instalar uv aquí. Puedes hacerlo tú con:\n    {manual}"


async def install_runtime(runtime: str, confirm_command: str | None = None) -> dict:
    """Instala un runtime SOLO si `confirm_command` coincide con el propuesto.

    Returns:
        {"ok", "message", "manual", "needs_confirmation", "command"}
        - needs_confirmation=True: no se ha ejecutado nada; `command` es el
          comando literal que hay que mostrar al usuario y devolver para confirmar.
        - manual=True: el usuario debe instalarlo él mismo (mensaje con la orden).
    """
    base = {"needs_confirmation": False, "command": None}
    if is_available(runtime):
        return {**base, "ok": True, "message": "Ya estaba disponible.", "manual": False}

    if runtime == "uv":
        prop = proposed_install("uv")
        if prop is None:
            return {**base, "ok": False, "message": _manual_hint_uv(), "manual": True}
        if confirm_command != prop["display"]:
            return {"ok": False, "manual": False, "needs_confirmation": True,
                    "command": prop["display"],
                    "message": ("Para activar este conector hay que instalar uv. "
                                f"Se ejecutará en tu equipo:\n    {prop['display']}")}
        ok, out = await _run(prop["argv"], 240)
        ensure_path_in_environ()
        if which("uvx"):
            return {**base, "ok": True, "message": "uv instalado correctamente.", "manual": False}
        detail = f" (detalle: {out.splitlines()[-1][:120]})" if out else ""
        return {**base, "ok": False, "manual": False,
                "message": f"No se pudo instalar uv{detail}.\n    Prueba a mano: {prop['display']}"}

    if runtime == "node":
        # Node requiere privilegios de administrador o un gestor de paquetes:
        # instalarlo automáticamente sería intrusivo y frágil.
        if sys.platform == "darwin":
            hint = ("Node.js hace falta para este conector. Instálalo con:\n"
                    "    brew install node\n"
                    "o descárgalo de https://nodejs.org")
        elif sys.platform == "win32":
            hint = ("Node.js hace falta para este conector. Instálalo con:\n"
                    "    winget install OpenJS.NodeJS\n"
                    "o descárgalo de https://nodejs.org")
        else:
            hint = ("Node.js hace falta para este conector. Instálalo con el gestor "
                    "de paquetes de tu sistema, p. ej.:\n"
                    "    sudo apt install nodejs npm")
        return {**base, "ok": False, "message": hint, "manual": True}

    return {**base, "ok": False, "message": f"Runtime desconocido: {runtime}", "manual": True}
