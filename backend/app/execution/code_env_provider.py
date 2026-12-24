"""code/env_provider.py — NEW-57: entornos prestados. Separa el bucle del agente del LUGAR donde se ejecuta una herramienta.

Interfaz `EnvironmentProvider` con ciclo de vida por llamada: `acquire` (crear o arrancar) → `run` (usar) → `release` (liberar o
apagar). `EnvironmentBroker.call` lo hace siempre en ese orden y libera en `finally`: un fallo no deja entornos huérfanos.

  · `local` (predeterminado): este ordenador, sin crear nada. `run_command` del agente sigue por su camino de siempre cuando el
    entorno es local (sin cambios de comportamiento).
  · `container`: el contenedor Linux de `code/environments.py` (docker/podman, ya detectado; nunca instala nada). Si estaba
    parado, se arranca para la llamada y se APAGA al liberar; si ya estaba en marcha, se deja como estaba. No monta el
    proyecto: los datos del proyecto no entran en él (una llamada que los necesite se rechaza con `no_project_data`).
  · Consentimiento: un proveedor cuyo `data_leaves_host` sea verdadero exige `consent=True` para llamadas con datos del proyecto.
    No hay proveedores remotos en esta versión (ninguna infraestructura remota obligatoria).
  · Límites: concurrencia por proveedor (`max_leases`), tiempo por llamada y tope de salida.
  · ENV-MLOPS-06: la salida de `local` se lee por un hilo con TOPE (antes `communicate()` acumulaba TODO en memoria: un `yes` o un
    log enorme tumbaba la app); límites POSIX de CPU/fichero/núcleo (+ memoria opcional con ANDROMEDA_ENV_MAX_MEM_MB, solo
    efectiva en Linux); venv/node del proyecto delante en el PATH; y un registro consultable de las últimas ejecuciones
    (`EnvironmentBroker.history`) con argumentos y salida sin secretos.
"""
from __future__ import annotations

import collections
import contextlib
import itertools
import os
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from app.code import environments as E

MAX_OUTPUT = 20000
READ_CAP = MAX_OUTPUT * 4              # bytes que se RETIENEN (la cola): UTF-8 usa ≤ 4 bytes por carácter
DRAIN_LIMIT = 64 * 1024 ** 2           # a partir de aquí el productor se corta (un `yes` no debe gastar CPU para siempre)
FSIZE_LIMIT = 1024 ** 3                # un comando no escribe un archivo de más de 1 GiB
HISTORY_MAX = 200
LONG_TIMEOUT = 600.0                   # preparación de un perfil de entorno (npm install, pip install…), solo a petición de la persona


@dataclass
class Lease:
    id: str
    provider: str
    cwd: str = ""
    started_by_us: bool = False
    created_at: float = field(default_factory=time.time)
    extra: dict = field(default_factory=dict)


class EnvironmentProvider:
    name = "base"
    data_leaves_host = False          # ¿salen datos del equipo al usarlo?
    project_data = False              # ¿puede ver los archivos del proyecto?
    max_leases = 1
    timeout = 60.0

    def available(self) -> bool:
        return True

    def acquire(self, lease: Lease, root: Path | None) -> None:          # crear/arrancar
        raise NotImplementedError

    def run(self, lease: Lease, argv: list[str], timeout: float) -> dict:
        raise NotImplementedError

    def release(self, lease: Lease) -> None:                              # liberar/apagar (idempotente)
        raise NotImplementedError


def _clean(text: str) -> str:
    """Sin secretos: valores de credenciales vivos (credentials.scrub) y patrones de claves/tokens (mcp.spill.redact_secrets)."""
    from app.security.redact import redact_secrets
    return redact_secrets(text)[0]


def sys_platform_linux() -> bool:
    import sys
    return sys.platform.startswith("linux")


class LocalProvider(EnvironmentProvider):
    name = "local"
    project_data = True
    max_leases = 8

    def acquire(self, lease: Lease, root: Path | None) -> None:
        lease.cwd = str(root or Path.cwd())

    @staticmethod
    def _limits(cpu_s: int, mem_mb: int):
        """Se ejecuta en el hijo antes de exec (solo POSIX). CPU = plazo + margen; sin volcados de memoria; archivos acotados."""
        def _apply() -> None:
            import resource
            for lim, val in ((getattr(resource, "RLIMIT_CPU", None), cpu_s), (getattr(resource, "RLIMIT_CORE", None), 0),
                             (getattr(resource, "RLIMIT_FSIZE", None), FSIZE_LIMIT)):
                if lim is not None:
                    with contextlib.suppress(ValueError, OSError):
                        resource.setrlimit(lim, (val, val))
            if mem_mb and sys_platform_linux():                # en macOS RLIMIT_AS no se aplica: no se finge
                with contextlib.suppress(ValueError, OSError):
                    resource.setrlimit(resource.RLIMIT_AS, (mem_mb << 20, mem_mb << 20))
        return _apply

    def run(self, lease: Lease, argv: list[str], timeout: float) -> dict:
        from app.execution.commands import kill_tree, minimal_env      # nunca el entorno completo del proceso (secretos)
        from app.execution import code_project_env as project_env
        # AUD-FILES-08: con subprocess.run, al vencer el plazo solo moría el hijo directo: `sh -c "…; sleep 600"` dejaba el sleep
        # (y cualquier servidor lanzado) HUÉRFANO y vivo. Grupo de procesos propio (POSIX) / árbol (Windows) y se mata entero.
        kw: dict = {"start_new_session": True} if os.name != "nt" else {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)}
        if os.name == "posix":
            try:
                mem = int(os.environ.get("ANDROMEDA_ENV_MAX_MEM_MB", "0") or 0)
            except ValueError:
                mem = 0
            kw["preexec_fn"] = self._limits(int(timeout) + 5, max(0, mem))   # nosec B603 — solo setrlimit
        env = minimal_env()
        env.update(project_env.env_overlay(Path(lease.cwd) if lease.cwd else None, env.get("PATH", "")))
        env.update({k: str(v) for k, v in (lease.extra.get("env") or {}).items() if k != "PATH"})   # perfil de entorno (validado)
        try:
            proc = subprocess.Popen(argv, cwd=lease.cwd or None, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,  # nosec B603
                                    stderr=subprocess.STDOUT, env=env, **kw)
        except OSError as exc:
            raise E.EnvError("exec_failed", 502) from exc
        tail, state = bytearray(), {"total": 0, "cut": False}

        def _drain() -> None:                                      # lee SIEMPRE (si no, el hijo se bloquea con la tubería llena)
            try:
                while chunk := proc.stdout.read(65536):
                    state["total"] += len(chunk)
                    tail.extend(chunk)
                    if len(tail) > READ_CAP * 2:
                        del tail[:len(tail) - READ_CAP]
                    if state["total"] > DRAIN_LIMIT and not state["cut"]:
                        state["cut"] = True
                        kill_tree(proc)
            except (OSError, ValueError):
                pass
        t = threading.Thread(target=_drain, daemon=True, name="env-local-drain")
        t.start()
        timed_out = False
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            kill_tree(proc)
            with contextlib.suppress(subprocess.TimeoutExpired, OSError, ValueError):
                proc.wait(timeout=5)
        t.join(timeout=5)                                          # un nieto que heredó la tubería no nos cuelga
        with contextlib.suppress(OSError, ValueError):
            proc.stdout.close()
        texto = bytes(tail[-READ_CAP:]).decode("utf-8", "replace")
        trunc = state["total"] > len(texto.encode("utf-8")) or len(texto) > MAX_OUTPUT
        if timed_out:
            return {"exit_code": None, "output": texto[-MAX_OUTPUT:], "timeout": True, "truncated": trunc, "bytes": state["total"]}
        out = texto[-MAX_OUTPUT:]
        if state["cut"]:
            out += f"\n… [comando detenido: más de {DRAIN_LIMIT} bytes de salida]"
        return {"exit_code": proc.returncode, "output": out, "timeout": False, "truncated": trunc, "bytes": state["total"],
                **({"output_limit": True} if state["cut"] else {})}

    def release(self, lease: Lease) -> None:
        return None


class ContainerProvider(EnvironmentProvider):
    name = "container"

    def __init__(self, finder=None, start=None, stop=None, run_exec=None):
        self._find = finder or (lambda: next((e for e in E.detect_all(force=True) if e.backend in ("docker", "podman")
                                              and e.available), None))
        self._start, self._stop, self._run_exec = start or E.start, stop or E.stop, run_exec or E.run_exec

    def available(self) -> bool:
        return self._find() is not None

    def acquire(self, lease: Lease, root: Path | None) -> None:
        env = self._find()
        if env is None:
            raise E.EnvError("unavailable", 409)
        if env.state != "booted":
            self._start(env)
            lease.started_by_us = True
            env.state = "booted"
        lease.extra["env"] = env

    def run(self, lease: Lease, argv: list[str], timeout: float) -> dict:
        try:
            r = self._run_exec(lease.extra["env"], argv, timeout)
        except TypeError:                                                 # inyectado en pruebas con la firma antigua
            r = self._run_exec(lease.extra["env"], argv)
        r["output"] = str(r.get("output") or "")[-MAX_OUTPUT:]
        return r

    def release(self, lease: Lease) -> None:
        env = lease.extra.pop("env", None)
        if env is not None and lease.started_by_us:
            lease.started_by_us = False
            self._stop(env)                                               # lo arrancamos nosotros: se apaga


class EnvironmentBroker:
    def __init__(self, providers: list[EnvironmentProvider] | None = None, default: str = "local"):
        ps = providers if providers is not None else [LocalProvider(), ContainerProvider()]
        self.providers = {p.name: p for p in ps}
        if default not in self.providers:
            raise ValueError("el proveedor predeterminado debe existir")
        self.default = default
        self._active: dict[str, Lease] = {}
        self._lock = threading.Lock()
        self._ids = itertools.count(1)
        self._history: collections.deque = collections.deque(maxlen=HISTORY_MAX)   # registro consultable de ejecuciones

    def describe(self) -> list[dict]:
        return [{"name": n, "default": n == self.default, "data_leaves_host": p.data_leaves_host,
                 "project_data": p.project_data, "max_leases": p.max_leases} for n, p in self.providers.items()]

    def active(self) -> list[dict]:
        with self._lock:
            return [{"id": lz.id, "provider": lz.provider, "created_at": lz.created_at} for lz in self._active.values()]

    def history(self, limit: int = 50, provider: str | None = None) -> list[dict]:
        """Últimas ejecuciones (más reciente primero). Argumentos y salida ya pasaron por `scrub`: nunca secretos."""
        with self._lock:
            rows = [r for r in reversed(self._history) if not provider or r["provider"] == provider]
        return rows[:max(1, min(int(limit), HISTORY_MAX))]

    def _record(self, lease: Lease, argv: list[str], t0: float, r: dict | None, error: str = "") -> None:
        scrub = _clean
        row = {"lease": lease.id, "provider": lease.provider, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t0)),
               "duration_ms": int((time.time() - t0) * 1000), "argv": [scrub(str(a))[:200] for a in argv[:20]],
               "cwd": Path(lease.cwd).name if lease.cwd else "", "error": error}
        if r is not None:
            row.update({"exit_code": r.get("exit_code"), "timeout": bool(r.get("timeout")), "truncated": bool(r.get("truncated")),
                        "bytes": r.get("bytes"), "output_tail": scrub(str(r.get("output") or ""))[-2000:]})
        with self._lock:
            self._history.append(row)

    def call(self, argv: list[str], *, provider: str | None = None, root: Path | None = None, needs_project: bool = False,
             consent: bool = False, timeout: float | None = None, env_extra: dict | None = None, long: bool = False) -> dict:
        """Concede un entorno para UNA llamada, la ejecuta y lo libera siempre. `env_extra`: variables del perfil de entorno
        (ya validadas, sin secretos); `long`: preparación lanzada por la persona (plazo de hasta LONG_TIMEOUT s)."""
        name = provider or self.default
        p = self.providers.get(name)
        if p is None:
            raise E.EnvError("unknown_provider", 400)
        if needs_project and not p.project_data:
            raise E.EnvError("no_project_data", 409)
        if needs_project and p.data_leaves_host and not consent:
            raise E.EnvError("consent_required", 403)
        if not argv or not all(isinstance(a, str) for a in argv):
            raise E.EnvError("bad_command", 400)
        with self._lock:
            if sum(1 for lz in self._active.values() if lz.provider == name) >= p.max_leases:
                raise E.EnvError("busy", 409)
            lease = Lease(id=f"{name}-{next(self._ids)}", provider=name, extra={"env": dict(env_extra or {})})
            self._active[lease.id] = lease
        t0 = time.time()
        r: dict | None = None
        err = ""
        try:
            p.acquire(lease, root)
            r = p.run(lease, list(argv), min(float(timeout or p.timeout), LONG_TIMEOUT if long else p.timeout))
            return {**r, "provider": name, "lease": lease.id}
        except E.EnvError as exc:
            err = exc.code
            raise
        finally:
            self._record(lease, argv, t0, r, err)
            try:
                p.release(lease)
            finally:
                with self._lock:
                    self._active.pop(lease.id, None)


_BROKER: EnvironmentBroker | None = None


def broker() -> EnvironmentBroker:
    global _BROKER
    if _BROKER is None:
        _BROKER = EnvironmentBroker()
    return _BROKER
