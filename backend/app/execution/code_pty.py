"""code/pty.py — PANE-02/03: terminal interactiva (PTY) del panel de Código, con backend por plataforma.

Seguridad (SEC-12): el entorno del hijo sale de una lista blanca (`child_env`; el token de sesión y las claves nunca entran,
tampoco en Windows), el cwd está dentro de una carpeta registrada (lo valida la ruta), se mata el árbol de procesos al
cerrar, hay un tope de terminales, un búfer circular para recargar la página sin perder lo escrito y contrapresión (no se lee
del PTY mientras el cliente no consuma). Es acción del usuario: ninguna herramienta del agente importa este módulo.

Plataformas (abstracción `PtyBackend`):
- POSIX: `pty` de la biblioteca estándar (`PosixBackend`).
- Windows: ConPTY a través de `pywinpty` (`ConPtyBackend`), EXTRA OPCIONAL (`backend/requirements-extras.txt`). Se importa de
  forma perezosa y se detecta en ejecución: si falta, `PtyUnavailable` con `reason="winpty_missing"` y el resto de Andromeda
  sigue igual. NO hay dependencia obligatoria nueva.
Aislamiento: si hay bubblewrap/Seatbelt, el shell va envuelto (`isolated`); si no, corre sin aislar y se informa (`mode`).
"""
from __future__ import annotations

import asyncio
import collections
import contextlib
import os
import signal
import subprocess  # nosec B404 — argv sin shell=True
import time
import uuid
from pathlib import Path

MAX_TERMINALS = 8
RING_BYTES = 262_144            # lo que se re-envía al recargar
CHUNK = 16_384                  # tope de bytes por lectura (límite de salida por mensaje)
MAX_WRITE = 65_536              # tope de bytes por escritura de entrada
IDLE_TTL_S = 1800               # sin cliente conectado durante 30 min → se cierra
TITLE_MAX = 60
COLS_RANGE, ROWS_RANGE = (2, 500), (2, 200)
_ENV_KEEP = ("PATH", "HOME", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR", "SHELL", "USER", "LOGNAME")
_ENV_KEEP_WIN = ("USERPROFILE", "TEMP", "TMP", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATHEXT", "APPDATA",
                 "LOCALAPPDATA", "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "HOMEDRIVE", "HOMEPATH")


class PtyUnavailable(RuntimeError):
    """No hay PTY utilizable (Windows sin `pywinpty`) o ya se alcanzó el tope. `reason`: winpty_missing | limit | ''."""

    def __init__(self, msg: str, reason: str = "") -> None:
        super().__init__(msg)
        self.reason = reason


def _is_windows() -> bool:
    return os.name == "nt"


def _load_winpty():
    """Importación perezosa de `pywinpty` (extra opcional). Punto de inyección en las pruebas (un ConPTY falso)."""
    import winpty  # type: ignore[import-not-found]  # noqa: PLC0415
    return winpty


def conpty_status() -> dict:
    """{supported, backend, reason}: lo que la interfaz necesita para decidir si ofrece el terminal."""
    if not _is_windows():
        return {"supported": True, "backend": "posix", "reason": ""}
    try:
        _load_winpty()
    except Exception:                                    # noqa: BLE001 — ImportError, DLL ausente, versión de Windows sin ConPTY…
        return {"supported": False, "backend": "conpty", "reason": "winpty_missing"}
    return {"supported": True, "backend": "conpty", "reason": ""}


def child_env() -> dict[str, str]:
    """Entorno del terminal: lista blanca + TERM para que los programas pinten bien. Nunca el token ni las claves."""
    from app.platform_support.env import build_child_env
    allow = _ENV_KEEP + (_ENV_KEEP_WIN if _is_windows() else ())
    return build_child_env("terminal", allow=allow, extra={"TERM": "xterm-256color", "COLORTERM": "truecolor"})


def login_shell() -> list[str]:
    if _is_windows():
        sh = os.environ.get("COMSPEC") or ""
        if not (os.path.isabs(sh) and os.path.isfile(sh)):
            sh = os.path.join(os.environ.get("SYSTEMROOT") or r"C:\Windows", "System32", "cmd.exe")
        return [sh]
    sh = os.environ.get("SHELL") or "/bin/sh"
    if not (os.path.isabs(sh) and os.access(sh, os.X_OK)):
        sh = "/bin/sh"
    return [sh, "-l"]


def clamp_size(cols: int, rows: int) -> tuple[int, int]:
    return max(COLS_RANGE[0], min(int(cols), COLS_RANGE[1])), max(ROWS_RANGE[0], min(int(rows), ROWS_RANGE[1]))


def _children_alive(pid: int) -> bool:
    try:
        import psutil
        return bool(psutil.Process(pid).children())
    except Exception:                                    # noqa: BLE001 — sin proceso, sin permisos…
        return False


# ── backends ────────────────────────────────────────────────────────────────────────────────────────────────────
class PtyBackend:
    """Contrato mínimo que `Terminal` necesita de una plataforma. `read` bloquea como mucho `timeout` s:
    devuelve bytes (≤ CHUNK), `b""` si aún no hay nada y `None` en EOF."""
    pid: int

    def read(self, timeout: float) -> bytes | None: raise NotImplementedError
    def write(self, data: bytes) -> None: raise NotImplementedError
    def resize(self, cols: int, rows: int) -> None: raise NotImplementedError
    def alive(self) -> bool: raise NotImplementedError
    def returncode(self) -> int | None: raise NotImplementedError
    def has_children(self) -> bool: return _children_alive(self.pid)
    def close(self) -> None: raise NotImplementedError


class PosixBackend(PtyBackend):
    def __init__(self, argv: list[str], cwd: Path, env: dict[str, str], cols: int, rows: int) -> None:
        import fcntl
        import pty
        import struct
        import termios
        self._fcntl, self._struct, self._termios = fcntl, struct, termios
        master, slave = pty.openpty()
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
        try:
            self.proc = subprocess.Popen(argv, cwd=str(cwd), env=env, stdin=slave, stdout=slave, stderr=slave,  # nosec B603
                                         start_new_session=True, close_fds=True)
        finally:
            os.close(slave)
        self.fd, self.pid = master, self.proc.pid

    def _esperar(self, timeout: float) -> bool:
        """¿Hay datos que leer? DBG-037: `select.select` revienta con ValueError si el descriptor es ≥ FD_SETSIZE (1024), algo normal en
        un proceso con muchas conexiones; con un fd alto se usa `selectors` (epoll/kqueue), que no tiene ese tope."""
        import select
        if self.fd < 1024:
            return bool(select.select([self.fd], [], [], timeout)[0])
        import selectors
        with selectors.DefaultSelector() as sel:
            sel.register(self.fd, selectors.EVENT_READ)
            return bool(sel.select(timeout))

    def read(self, timeout: float) -> bytes | None:
        try:
            if not self._esperar(timeout):
                return b""
            datos = os.read(self.fd, CHUNK)
            return datos if datos else None              # lectura vacía con el fd legible = EOF (antes: bucle sin fin)
        except (OSError, ValueError):
            return None

    def fileno(self) -> int:
        """DBG-038: descriptor que el bucle de eventos puede vigilar con `add_reader` (sin hilo por terminal)."""
        return self.fd

    def read_ready(self) -> bytes | None:
        """Lee lo que ya hay, sin esperar (llamar cuando el fd es legible). None = EOF o descriptor cerrado."""
        try:
            datos = os.read(self.fd, CHUNK)
            return datos if datos else None
        except BlockingIOError:
            return b""
        except (OSError, ValueError):
            return None

    def write(self, data: bytes) -> None:
        """Escribe TODO (os.write puede aceptar solo una parte)."""
        vista = memoryview(data)
        with contextlib.suppress(OSError):
            while vista:
                n = os.write(self.fd, vista)
                vista = vista[n:]

    def resize(self, cols: int, rows: int) -> None:
        with contextlib.suppress(OSError):
            self._fcntl.ioctl(self.fd, self._termios.TIOCSWINSZ, self._struct.pack("HHHH", rows, cols, 0, 0))
        with contextlib.suppress(OSError, ProcessLookupError):
            os.killpg(self.proc.pid, signal.SIGWINCH)

    def alive(self) -> bool:
        return self.proc.poll() is None

    def returncode(self) -> int | None:
        return self.proc.poll()

    def close(self) -> None:
        """Mata el GRUPO de procesos (sin huérfanos) y recoge el estado."""
        if self.proc.poll() is None:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(self.proc.pid, signal.SIGHUP)
            try:
                self.proc.wait(timeout=1.0)
            except subprocess.TimeoutExpired:
                with contextlib.suppress(ProcessLookupError, PermissionError):
                    os.killpg(self.proc.pid, signal.SIGKILL)
                with contextlib.suppress(subprocess.TimeoutExpired):
                    self.proc.wait(timeout=2.0)
        with contextlib.suppress(OSError):
            os.close(self.fd)


class ConPtyBackend(PtyBackend):
    """ConPTY vía `pywinpty` (`winpty.PtyProcess`). NO verificado contra un Windows real (ver docs/dev/pane02-conpty.md).
    `winpty` es el módulo importado de forma perezosa (o un falso en las pruebas)."""

    def __init__(self, winpty, argv: list[str], cwd: Path, env: dict[str, str], cols: int, rows: int) -> None:
        self._p = winpty.PtyProcess.spawn(argv, cwd=str(cwd), env=env, dimensions=(rows, cols))
        import codecs
        self._dec = codecs.getincrementaldecoder("utf-8")(errors="replace")   # DBG-039: un carácter partido entre dos trozos no se corrompe
        self.pid = int(getattr(self._p, "pid", 0) or 0)
        self._closed = False

    def read(self, timeout: float) -> bytes | None:
        if self._closed:
            return None
        try:
            txt = self._p.read(CHUNK // 4)               # ≤ CHUNK bytes en UTF-8 (4 por carácter como máximo)
        except EOFError:
            return None
        except OSError:
            return None
        if not txt:
            if not self.alive():
                return None
            time.sleep(min(timeout, 0.05))               # algunas versiones devuelven "" sin bloquear: sin espera activa
            return b""
        return (txt if isinstance(txt, bytes) else txt.encode("utf-8", "replace"))[:CHUNK]

    def write(self, data: bytes) -> None:
        with contextlib.suppress(OSError, EOFError):
            self._p.write(self._dec.decode(data))

    def resize(self, cols: int, rows: int) -> None:
        with contextlib.suppress(OSError, EOFError, ValueError):
            self._p.setwinsize(rows, cols)

    def alive(self) -> bool:
        try:
            return bool(self._p.isalive())
        except (OSError, EOFError):
            return False

    def returncode(self) -> int | None:
        if self.alive():
            return None
        code = getattr(self._p, "exitstatus", None)
        return code if isinstance(code, int) else 0

    def close(self) -> None:
        """Cierra el pseudoconsola (ConPTY mata los procesos adjuntos) y, si queda algo, `taskkill /T` sobre el árbol."""
        if self._closed:
            return
        self._closed = True
        pid = self.pid
        with contextlib.suppress(Exception):
            if self._p.isalive():
                self._p.terminate(force=True)
        with contextlib.suppress(Exception):
            self._p.close(force=True)
        if pid and self.alive():                         # pragma: no cover — solo Windows real
            with contextlib.suppress(OSError, subprocess.SubprocessError):
                subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=3)  # nosec B603 B607


def make_backend(argv: list[str], cwd: Path, env: dict[str, str], cols: int, rows: int) -> PtyBackend:
    """Elige el backend de la plataforma. Windows sin `pywinpty` → `PtyUnavailable(reason="winpty_missing")`."""
    if _is_windows():
        try:
            winpty = _load_winpty()
        except Exception as exc:                         # noqa: BLE001
            raise PtyUnavailable("La terminal interactiva en Windows necesita el extra opcional `pywinpty` (ConPTY): "
                                 "pip install -r backend/requirements-extras.txt", "winpty_missing") from exc
        return ConPtyBackend(winpty, argv, cwd, env, cols, rows)
    return PosixBackend(argv, cwd, env, cols, rows)


class Terminal:
    def __init__(self, tid: str, cwd: Path, folder: str, *, isolated: bool = True, cols: int = 80, rows: int = 24) -> None:
        self.id, self.cwd, self.folder, self.title = tid, cwd, folder, "Terminal"
        self.created, self.last_client = time.time(), time.time()
        self.ring: collections.deque[bytes] = collections.deque()
        self._ring_n = 0
        self.queue: asyncio.Queue[bytes | None] | None = None
        self.exit_code: int | None = None
        argv, self.mode = login_shell(), "normal"
        if isolated:
            from app.execution import sandbox
            info = sandbox.detect()
            if (motivo := sandbox.blocked_by_policy(info)):      # AND-71/AND-05: falla cerrado; ANDROMEDA_SANDBOX=off lo desactiva a propósito
                raise PtyUnavailable(motivo, "sandbox_blocked")
            if info.kind not in ("none", "", None):
                argv, self.mode = sandbox.wrap_argv(argv, cwd, info), "isolated"
        cols, rows = clamp_size(cols, rows)
        self.backend = make_backend(argv, cwd, child_env(), cols, rows)
        self._task: asyncio.Task | None = None
        self._vigilado: int | None = None

    # ── ciclo de vida ──
    def start(self) -> None:
        self._task = asyncio.get_running_loop().create_task(self._pump())

    async def _pump(self) -> None:
        """DBG-038: con backend POSIX el bucle de eventos avisa cuando hay datos (add_reader); nada de un hilo del pool
        bloqueado 0,25 s en cada terminal. ConPTY (Windows) no tiene descriptor vigilable y conserva la lectura con sondeo."""
        loop = asyncio.get_running_loop()
        while True:
            data = await self._leer(loop)
            if data is None:                                     # EOF: el shell terminó
                break
            if not data:
                if not self.backend.alive() and self.exit_code is None:
                    self.exit_code = self.backend.returncode()
                continue
            self._remember(data)
            if self.queue is not None:
                await self.queue.put(data)                       # contrapresión: no se lee más hasta que el cliente consuma
        # HF121-21: el EOF del PTY puede llegar unos ms antes de que el proceso termine del todo; sin esta espera (≤ 1 s) se
        # avisaba del cierre sin código de salida.
        for _ in range(50):
            if not self.backend.alive():
                break
            await asyncio.sleep(0.02)
        self.exit_code = self.backend.returncode() if not self.backend.alive() else self.exit_code
        if self.queue is not None:
            await self.queue.put(None)

    async def _leer(self, loop) -> bytes | None:
        fd_de = getattr(self.backend, "fileno", None)
        if fd_de is None or not hasattr(self.backend, "read_ready"):
            return await loop.run_in_executor(None, self.backend.read, 0.25)
        fd = fd_de()
        listo = loop.create_future()
        try:
            loop.add_reader(fd, lambda: listo.done() or listo.set_result(None))
        except (NotImplementedError, OSError, ValueError, RuntimeError):
            return await loop.run_in_executor(None, self.backend.read, 0.25)   # bucle sin add_reader (Proactor) o fd ya cerrado
        self._vigilado = fd
        try:
            await listo
        finally:
            self._dejar_de_vigilar()
        return self.backend.read_ready()

    def _dejar_de_vigilar(self) -> None:
        fd, self._vigilado = getattr(self, "_vigilado", None), None
        if fd is None:
            return
        with contextlib.suppress(Exception):
            asyncio.get_running_loop().remove_reader(fd)

    def _remember(self, data: bytes) -> None:
        self.ring.append(data)
        self._ring_n += len(data)
        while self._ring_n > RING_BYTES and len(self.ring) > 1:
            self._ring_n -= len(self.ring.popleft())

    def replay(self) -> bytes:
        return b"".join(self.ring)

    def attach(self) -> asyncio.Queue:
        self.queue = asyncio.Queue(maxsize=256)
        self.last_client = time.time()
        return self.queue

    def detach(self) -> None:
        self.queue = None
        self.last_client = time.time()

    @property
    def alive(self) -> bool:
        return self.backend.alive()

    # ── entrada ──
    def write(self, data: bytes) -> None:
        if self.alive and data:
            for i in range(0, len(data), MAX_WRITE):     # DBG-039: los pegados grandes se trocean, ya no se truncan
                self.backend.write(data[i:i + MAX_WRITE])

    def resize(self, cols: int, rows: int) -> None:
        cols, rows = clamp_size(cols, rows)
        self.backend.resize(cols, rows)

    def has_children(self) -> bool:
        """¿Hay algo ejecutándose además del shell? (para confirmar antes de cerrar). Mejor esfuerzo (psutil)."""
        return self.backend.has_children()

    def close(self) -> None:
        """Cierra el backend (árbol de procesos sin huérfanos), cancela la lectura y recoge el estado. Idempotente."""
        with contextlib.suppress(RuntimeError):                  # sin bucle en marcha (cierre desde un hilo) no hay nada que quitar
            self._dejar_de_vigilar()                            # antes de cerrar el fd: no se deja un lector sobre un descriptor muerto
        self.backend.close()
        if self.exit_code is None:
            self.exit_code = self.backend.returncode()
        if self._task is not None:
            self._task.cancel()
        q = self.queue
        if q is not None:                                        # UI-B: «matar» con el panel abierto avisa {type: exit}; antes la
            with contextlib.suppress(Exception):                  # lectura se cancelaba y el socket se quedaba colgado sin final
                while q.full():
                    q.get_nowait()
                q.put_nowait(None)

    def info(self) -> dict:
        return {"id": self.id, "title": self.title, "folder": self.folder, "alive": self.alive, "mode": self.mode,
                "cwd": str(self.cwd), "exit_code": self.exit_code}


class Hub:
    """Terminales vivas del proceso (una por pestaña). Se reanudan por id al recargar la página."""

    def __init__(self) -> None:
        self.items: dict[str, Terminal] = {}

    def create(self, cwd: Path, folder: str, **kw) -> Terminal:
        self.reap()
        if len(self.items) >= MAX_TERMINALS:
            raise PtyUnavailable(f"Máximo {MAX_TERMINALS} terminales abiertas: cierra alguna.")
        t = Terminal(uuid.uuid4().hex[:12], cwd, folder, **kw)
        t.start()
        self.items[t.id] = t
        return t

    def get(self, tid: str) -> Terminal | None:
        return self.items.get(tid)

    def list(self, folder: str | None = None) -> list[dict]:
        self.reap()
        return [t.info() for t in self.items.values() if folder is None or t.folder == folder]

    def close(self, tid: str) -> bool:
        t = self.items.pop(tid, None)
        if t is None:
            return False
        t.close()
        return True

    def reap(self) -> None:
        now = time.time()
        for tid, t in list(self.items.items()):
            if t.queue is None and (now - t.last_client > IDLE_TTL_S or (not t.alive and now - t.last_client > 60)):
                self.close(tid)

    def close_all(self) -> None:
        for tid in list(self.items):
            self.close(tid)


HUB = Hub()
