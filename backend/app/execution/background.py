"""HAR-A03: comandos en segundo plano para Andromeda Code (servidores de desarrollo, `npm install`, tests largos).

`run_command` con `background: true` arranca el proceso aquí y vuelve enseguida con un id; `command_output` lee lo nuevo y el
estado; `command_stop` lo mata. Reglas:
- Mismo aislamiento y mismo entorno mínimo que `run_command` (agent/sandbox.py); el permiso se pide igual, por comando.
- Cada proceso va en su propio grupo y se apunta en core/processes.py (dueño `agentbg:<id>`): al cerrar la app, o con
  `stop_all`, se mata el árbol entero. Nada queda huérfano.
- Sobrevive entre turnos de la misma sesión (vive en el proceso del backend, no en el turno).
- Salida acotada: anillo de `RING_CAP` bytes; lo que se pierde por el principio se cuenta y se dice.
- Tope de `MAX_BG` procesos vivos a la vez.
- AppContainer (Windows) no admite este modo: se rechaza con el motivo, no se relaja el aislamiento.
"""
from __future__ import annotations

import atexit
import os
import socket
import subprocess  # nosec B404 — argv sin shell=True
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from app.execution.tools import ToolError

MAX_BG = 4
MAX_DONE = 16               # terminados que se conservan para leer su salida; los más viejos se olvidan
RING_CAP = 64 * 1024
READ_MAX = 8000


@dataclass
class BgProc:
    id: str
    argv: list[str]
    command: str
    cwd: str
    session: str
    proc: subprocess.Popen
    started: float = field(default_factory=time.time)
    buf: bytearray = field(default_factory=bytearray)
    dropped: int = 0            # bytes perdidos por el principio del anillo
    total: int = 0              # bytes leídos en total
    cursor: int = 0             # posición absoluta hasta la que ya se entregó salida al modelo
    port: int | None = None
    job: object = None
    lock: threading.Lock = field(default_factory=threading.Lock)

    def alive(self) -> bool:
        return self.proc.poll() is None

    def info(self) -> dict:
        return {"id": self.id, "command": self.command, "cwd": self.cwd, "session": self.session, "pid": self.proc.pid,
                "alive": self.alive(), "exit_code": self.proc.poll(), "started": self.started, "port": self.port,
                "bytes": self.total}


_lock = threading.Lock()
_procs: dict[str, BgProc] = {}


def _reader(p: BgProc) -> None:
    out = p.proc.stdout
    while True:
        try:
            chunk = out.read1(65536) if hasattr(out, "read1") else out.read(65536)
        except (OSError, ValueError):
            break
        if not chunk:
            break
        with p.lock:
            p.buf += chunk
            p.total += len(chunk)
            if len(p.buf) > RING_CAP:
                sobra = len(p.buf) - RING_CAP
                del p.buf[:sobra]
                p.dropped += sobra
    # Fin de la salida: cerrar la tubería (antes quedaba abierta un descriptor por comando para siempre) y recoger el proceso
    # para que no quede zombi. Sin bloquear indefinidamente: un hijo que cerró stdout puede seguir vivo.
    try:
        out.close()
    except OSError:
        pass
    try:
        p.proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass


def _forget_finished() -> None:
    """Olvida los terminados más viejos por encima de MAX_DONE (antes `_procs` crecía con cada comando lanzado)."""
    from app.execution import sandbox
    from app.core import processes
    with _lock:
        muertos = [b for b, q in _procs.items() if not q.alive()]
        fuera = [_procs.pop(b) for b in muertos[: max(0, len(muertos) - MAX_DONE)]]
    for q in fuera:
        processes.unregister(q.proc.pid)
        sandbox.close_job(q.job)


def _alive_count() -> int:
    with _lock:
        return sum(1 for p in _procs.values() if p.alive())


_reserved = 0      # arranques en curso: cuentan para MAX_BG entre la comprobación y el alta (antes, carrera TOCTOU)


def _reserve() -> None:
    global _reserved
    with _lock:
        if sum(1 for p in _procs.values() if p.alive()) + _reserved >= MAX_BG:
            raise ToolError(f"ya hay {MAX_BG} comandos en segundo plano: detén alguno con command_stop")
        _reserved += 1


def _unreserve() -> None:
    global _reserved
    with _lock:
        _reserved = max(0, _reserved - 1)


def start(argv: list[str], cwd, *, command: str = "", session: str = "", port: int | None = None, extra: dict | None = None) -> BgProc:
    from app.execution import sandbox
    from app.execution.commands import minimal_env
    from app.core import processes
    from app.platform_support.subprocess import NO_WINDOW_FLAGS, no_window_startupinfo
    _reserve()
    try:
        return _start(argv, cwd, command=command, session=session, port=port, extra=extra)
    finally:
        _unreserve()


def _start(argv: list[str], cwd, *, command: str, session: str, port: int | None, extra: dict | None = None) -> BgProc:
    from app.execution import sandbox
    from app.execution.commands import minimal_env
    from app.core import processes
    from app.platform_support.subprocess import NO_WINDOW_FLAGS, no_window_startupinfo
    info = sandbox.detect()
    if (why := sandbox.blocked_by_policy(info)):
        raise ToolError(why)
    if info.kind == "appcontainer":
        raise ToolError("el AppContainer de Windows no admite comandos en segundo plano: ejecútalo sin background")
    perfil_net, why = sandbox.tool_profile_gate("run_command")      # NEW-56: lo lanza run_command (background: true)
    if why:
        raise ToolError(why)
    if (extra or {}).get("env_profile_net") == "off":                # perfil de entorno «sin red»: mismo criterio que en primer plano
        if sandbox.wrap_argv(["x"], Path(cwd), info) == ["x"] or not getattr(info, "network_blocked", True):
            raise ToolError("el perfil de entorno de esta carpeta es «sin red» y este equipo no puede aislar la red del comando")
        perfil_net = False
    from app.execution.commands import egress_plan
    eg = egress_plan(info, (extra or {})) if perfil_net is False and (extra or {}).get("skill_net") is None else {}   # AND-70 (default OFF)
    full = sandbox.wrap_argv(list(argv), Path(cwd), info, network=perfil_net,
                             read_only=sandbox.tool_profile_read_only("run_command"), **(eg.get("kwargs") or {}))
    kw: dict = {}
    if os.name == "nt":
        kw = {"creationflags": NO_WINDOW_FLAGS | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
              "startupinfo": no_window_startupinfo()}
    else:
        kw = {"start_new_session": True}
    try:
        from app.execution.commands import _with_profile
        proc = subprocess.Popen(full, cwd=str(cwd), env=_with_profile(eg.get("env") or minimal_env(), extra), stdin=subprocess.DEVNULL,  # nosec B603
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **kw)
    except (FileNotFoundError, PermissionError, OSError) as exc:
        raise ToolError(f"no se pudo ejecutar {argv[0]!r}: {exc}") from exc
    bid = uuid.uuid4().hex[:8]
    p = BgProc(bid, list(argv), command or " ".join(argv), str(cwd), session, proc, port=port)
    if info.kind == "jobobject":
        p.job, _ = sandbox.try_apply_job(proc.pid)
    processes.register(proc, f"agentbg:{bid}", group=True)
    threading.Thread(target=_reader, args=(p,), name=f"bg-{bid}", daemon=True).start()
    with _lock:
        _procs[bid] = p
    _forget_finished()
    return p


def get(bid: str) -> BgProc | None:
    with _lock:
        return _procs.get(bid)


def listing(session: str | None = None) -> list[dict]:
    with _lock:
        return [p.info() for p in _procs.values() if session is None or p.session == session]


def read_new(p: BgProc, limit: int = READ_MAX) -> tuple[str, int]:
    """Salida nueva desde la última lectura del modelo y cuántos bytes se perdieron entre medias (anillo lleno)."""
    with p.lock:
        inicio = p.total - len(p.buf)
        perdidos = max(0, inicio - p.cursor)
        desde = max(p.cursor, inicio) - inicio
        datos = bytes(p.buf[desde:desde + limit * 4])
        txt = datos.decode("utf-8", "replace")[:limit]
        p.cursor = inicio + desde + len(txt.encode("utf-8"))
    return txt, perdidos


def tail(p: BgProc, limit: int = READ_MAX) -> str:
    """Las últimas `limit` letras (para la interfaz; no mueve el cursor del modelo)."""
    with p.lock:
        return bytes(p.buf[-limit * 4:]).decode("utf-8", "replace")[-limit:]


def stop(bid: str, timeout: float = 3.0) -> bool:
    from app.execution import sandbox
    from app.execution.commands import kill_tree
    from app.core import processes
    with _lock:
        p = _procs.pop(bid, None)
    if p is None:
        return False
    if p.alive():
        if os.name != "nt":
            import signal
            try:
                os.killpg(p.proc.pid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError):
                pass
            try:
                p.proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                kill_tree(p.proc, p.job)
        else:
            kill_tree(p.proc, p.job)
    try:
        p.proc.wait(timeout=2)
    except subprocess.TimeoutExpired:
        pass
    sandbox.close_job(p.job)
    processes.unregister(p.proc.pid)
    return True                                   # la tubería la cierra `_reader` al llegar al final de la salida


def stop_session(session: str) -> int:
    with _lock:
        ids = [b for b, p in _procs.items() if p.session == session]
    return sum(1 for b in ids if stop(b))


def stop_all() -> int:
    with _lock:
        ids = list(_procs)
    n = sum(1 for b in ids if stop(b, timeout=1.0))
    try:                                          # AND-70: el proxy de salida de run_command no sobrevive a sus procesos
        from app.core import egress_proxy
        egress_proxy.stop_component("tool:run_command")
    except Exception:                             # noqa: BLE001
        pass
    return n


def port_open(port: int, host: str = "127.0.0.1", timeout: float = 0.3) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def wait_ready(p: BgProc, seconds: float) -> bool:
    """Espera (acotada) a que el puerto declarado escuche o a que el proceso muera. True si escucha."""
    fin = time.time() + seconds
    while time.time() < fin and p.alive():
        if p.port and port_open(p.port):
            return True
        time.sleep(0.2)
    return bool(p.port and p.alive() and port_open(p.port))


atexit.register(stop_all)
