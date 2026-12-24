"""core/processes.py — Registro central de los procesos hijos que lanza Andromeda (CORE-05).

Cada proceso que lanza la app (servidores MCP, `ollama serve` lanzado por la app de escritorio y, cuando existan, el PTY
de la terminal o el Chromium del navegador) se apunta aquí con su DUEÑO. Al salir, normal o por excepción, se cierran
de forma ordenada: primero SIGTERM al grupo de procesos (o terminate en Windows), y tras una espera corta, SIGKILL.

Regla: solo se cierran procesos APUNTADOS aquí. Nunca se busca por nombre (`pkill ollama`) ni se toca un proceso que
la app no lanzó: si Ollama ya estaba corriendo al abrir Andromeda, no se registra y no se cierra.

Solo biblioteca estándar: lo usa también desktop.py antes de importar el paquete `app`.
"""
from __future__ import annotations

import atexit
import logging
import os
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field

logger = logging.getLogger("andromeda.processes")


@dataclass
class Child:
    pid: int
    owner: str                      # "mcp:<id>", "ollama", "pty", "chromium"…
    group: bool                     # True si se lanzó con su propio grupo (start_new_session / CREATE_NEW_PROCESS_GROUP)
    proc: object = field(default=None, repr=False)     # Popen o asyncio Process, si se tiene
    started: float = field(default_factory=time.time)


_lock = threading.Lock()
_children: dict[int, Child] = {}


def register(proc, owner: str, *, group: bool = True) -> Child:
    """Apunta un proceso hijo. `proc` puede ser un Popen, un asyncio.subprocess.Process o un pid."""
    pid = int(proc if isinstance(proc, int) else proc.pid)
    c = Child(pid=pid, owner=owner, group=group, proc=None if isinstance(proc, int) else proc)
    with _lock:
        _children[pid] = c
    return c


def unregister(proc_or_pid) -> None:
    pid = int(proc_or_pid if isinstance(proc_or_pid, int) else proc_or_pid.pid)
    with _lock:
        _children.pop(pid, None)


def children() -> list[Child]:
    with _lock:
        return list(_children.values())


def _alive(pid: int) -> bool:
    if sys.platform == "win32":
        try:
            out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True, timeout=5)
            return str(pid) in out.stdout
        except Exception:                                    # noqa: BLE001
            return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:                                                     # Linux: un zombi ajeno (ya terminó) no cuenta como vivo
        with open(f"/proc/{pid}/status", encoding="ascii", errors="replace") as fh:
            if "\nState:\tZ" in fh.read():
                return False
    except OSError:
        pass
    # un zombi (ya terminó, sin recoger) cuenta como muerto
    try:
        wpid, _ = os.waitpid(pid, os.WNOHANG)
        return wpid == 0
    except ChildProcessError:
        return True                                          # no es hijo directo nuestro: no se puede recoger, sigue vivo


def _signal(c: Child, kill: bool) -> None:
    if sys.platform == "win32":
        if c.proc is not None and hasattr(c.proc, "kill"):
            try:
                (c.proc.kill if kill else c.proc.terminate)()
                return
            except Exception:                                # noqa: BLE001
                pass
        # /T: árbol de procesos de ESE pid (el nuestro), nunca por nombre
        subprocess.run(["taskkill", "/PID", str(c.pid), "/T"] + (["/F"] if kill else []), capture_output=True, timeout=10)
        return
    sig = signal.SIGKILL if kill else signal.SIGTERM
    try:
        if c.group:
            os.killpg(c.pid, sig)                            # el grupo tiene el mismo id que el líder que lanzamos
        else:
            os.kill(c.pid, sig)
    except (ProcessLookupError, PermissionError):
        pass


def terminate_all(timeout: float = 3.0, *, owner_prefix: str = "") -> int:
    """Cierra los procesos apuntados (todos, o los de un dueño). Devuelve cuántos había. Idempotente."""
    objetivo = [c for c in children() if c.owner.startswith(owner_prefix)]
    for c in objetivo:
        _signal(c, kill=False)
    fin = time.time() + timeout
    vivos = objetivo
    while vivos and time.time() < fin:
        time.sleep(0.05)
        vivos = [c for c in vivos if _alive(c.pid)]
    for c in vivos:
        logger.warning(f"{c.owner} (pid {c.pid}) no se cerró a tiempo: se fuerza")
        _signal(c, kill=True)
    for c in objetivo:
        if c.proc is not None and hasattr(c.proc, "wait") and not hasattr(c.proc, "_transport"):
            try:
                c.proc.wait(timeout=1)                       # recoger el Popen para no dejar zombis
            except Exception:                                # noqa: BLE001
                pass
        unregister(c.pid)
    if objetivo:
        logger.info(f"Procesos hijos cerrados: {len(objetivo)}")
    return len(objetivo)


atexit.register(terminate_all)     # cierre forzado por excepción no capturada o sys.exit: también se limpian
