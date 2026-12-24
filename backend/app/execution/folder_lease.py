"""folder_lease.py — ACC-03 / D5: como mucho UNA tarea que escribe por carpeta.

Toda raíz donde escribe un trabajo (carpeta de Code, worktree, workspace global del chat en modo agente, carpeta de un
proyecto o tarea programada en modo `act`) se reserva mientras dura el trabajo. Las tareas de solo lectura (modo plan) no
reservan y conviven con el que escribe.

  · Clave: la misma huella que `code.folders.folder_id` sobre la ruta RESUELTA (un worktree es otra ruta: otra reserva).
  · Dentro del proceso: un candado y una tabla de reservas vivas.
  · Entre procesos (otra ventana u otra instancia de la app con la misma carpeta de datos): un archivo pequeño
    `<datos>/code_leases/<clave>.json`, creado en exclusiva (O_EXCL) y con permisos 0600. Solo lleva metadatos
    (id del trabajo, conversación, modo, origen, pid, inicio): NUNCA el texto de la tarea ni el título.
  · Reserva muerta: se recupera (con entrada en el registro) si su pid ya no vive, o si es de este proceso y su titular
    ya no está vivo. Nunca se quita a un titular vivo.
  · Al liberar se informa de los procesos en segundo plano que siguen vivos en esa carpeta (no se matan: suelen ser
    servidores que la persona quiere mantener).
"""
from __future__ import annotations

import contextvars
import functools
import json
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

LEASE_DIR = "code_leases"
CORRUPT_GRACE_S = 10.0          # un archivo de reserva ilegible más viejo que esto es basura (escritura a medias de un proceso caído)
_ORIGINS = ("job", "thread", "schedule")


class FolderBusy(Exception):
    """La carpeta ya tiene una tarea que escribe. `holder`: lo que se puede enseñar (sin texto de la tarea)."""

    def __init__(self, holder: dict):
        super().__init__("folder_busy")
        self.holder = holder


def lease_key(root: str | Path) -> str:
    from app.code.folders import folder_id
    return folder_id(Path(root).resolve())


def _pid_alive(pid) -> bool:
    from app.cli_session import pid_alive
    return pid_alive(pid)


@dataclass
class Lease:
    key: str
    root: str
    holder: dict                                   # lo que va al archivo (sin texto)
    title: str = ""                                # solo en memoria: para el aviso «en uso por…»
    alive: Callable[[], bool] = field(default=lambda: True)
    released: bool = False
    manager: LeaseManager | None = None

    def bind(self, job_id: str, alive: Callable[[], bool]) -> None:
        """El trabajo ya existe: su vida decide si la reserva sigue viva."""
        self.holder["job_id"] = str(job_id)
        self.alive = alive

    def release(self, reason: str = "done") -> dict:
        return self.manager.release(self, reason) if self.manager is not None else {"released": False, "background": []}


def _public(holder: dict, title: str = "") -> dict:
    """Lo que ve la interfaz y el 409. `same_app`: el titular es de este proceso (si no, es otra ventana o instancia)."""
    return {"job_id": str(holder.get("job_id") or ""), "title": title, "mode": holder.get("mode") or "",
            "origin": holder.get("origin") or "job", "started": holder.get("started"),
            "same_app": holder.get("pid") == os.getpid()}


class LeaseManager:
    def __init__(self, data_dir: str | Path):
        self.dir = Path(data_dir) / LEASE_DIR
        self._lock = threading.Lock()
        self._held: dict[str, Lease] = {}

    # ── archivo ───────────────────────────────────────────────────────────────
    def _path(self, key: str) -> Path:
        return self.dir / f"{key}.json"

    def _read(self, key: str) -> dict | None:
        try:
            d = json.loads(self._path(key).read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else None
        except (OSError, ValueError):
            return None

    def _create(self, key: str, holder: dict) -> bool:
        """Crea el archivo en exclusiva. False si ya existe."""
        self.dir.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.dir, 0o700)
        except OSError:
            pass
        flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0)
        try:
            fd = os.open(self._path(key), flags, 0o600)
        except FileExistsError:
            return False
        with os.fdopen(fd, "wb") as fh:
            fh.write(json.dumps(holder, ensure_ascii=False).encode("utf-8"))
            fh.flush()
            os.fsync(fh.fileno())
        return True

    def _unlink_if(self, key: str, job_id: str | None) -> None:
        """Borra el archivo solo si sigue siendo de `job_id` (None: sea de quien sea, para basura ilegible)."""
        d = self._read(key)
        if job_id is not None and (d is None or str(d.get("job_id")) != str(job_id)):
            return
        try:
            self._path(key).unlink()
        except OSError:
            pass

    def _file_holder_alive(self, key: str, d: dict | None) -> bool:
        if d is None:                                          # ilegible: un proceso pudo estar escribiéndolo ahora mismo
            try:
                return time.time() - self._path(key).stat().st_mtime < CORRUPT_GRACE_S
            except OSError:
                return False
        if d.get("pid") == os.getpid():                        # de este proceso: solo vale si está en la tabla (y vivo)
            cur = self._held.get(key)
            return cur is not None and str(cur.holder.get("job_id")) == str(d.get("job_id")) and _safe_alive(cur)
        return _pid_alive(d.get("pid"))

    @staticmethod
    def _log_reclaim(key: str, d: dict | None, why: str) -> None:
        try:
            from app.observability import diagnostics as _dg
            _dg.log("code", "reserva de carpeta recuperada", data={"key": key, "job": (d or {}).get("job_id"),
                                                                    "pid": (d or {}).get("pid"), "why": why}, level="warning")
        except Exception:                                      # noqa: BLE001 — el registro nunca impide trabajar
            pass

    # ── API ───────────────────────────────────────────────────────────────────
    def acquire(self, root: str | Path, *, job_id: str, mode: str, origin: str = "job", conv: str = "", title: str = "",
                incognito: bool = False) -> Lease:
        """Reserva `root` para un trabajo que escribe o lanza FolderBusy con el titular."""
        key = lease_key(root)
        holder = {"key": key, "job_id": str(job_id), "conv": "" if incognito else str(conv)[:80], "mode": str(mode)[:20],
                  "origin": origin if origin in _ORIGINS else "job", "pid": os.getpid(), "started": time.time()}
        with self._lock:
            cur = self._held.get(key)
            if cur is not None:
                if _safe_alive(cur):
                    raise FolderBusy(_public(cur.holder, cur.title))
                self._log_reclaim(key, cur.holder, "el titular de este proceso ya terminó")
                self._held.pop(key, None)
                cur.released = True
                self._unlink_if(key, cur.holder.get("job_id"))
            for _ in range(3):
                if self._create(key, holder):
                    break
                d = self._read(key)
                if self._file_holder_alive(key, d):
                    raise FolderBusy(_public(d or {}))
                self._log_reclaim(key, d, "proceso muerto" if d else "archivo ilegible")
                self._unlink_if(key, (d or {}).get("job_id") if d else None)
            else:                                              # otro proceso la gana una y otra vez: se trata como ocupada
                raise FolderBusy(_public(self._read(key) or {}))
            lease = Lease(key=key, root=str(Path(root).resolve()), holder=holder, title="" if incognito else str(title)[:120],
                          manager=self)
            self._held[key] = lease
            return lease

    def release(self, lease: Lease, reason: str = "done") -> dict:
        """Libera (idempotente). Devuelve los procesos en segundo plano que siguen vivos en esa carpeta (solo id y puerto)."""
        with self._lock:
            if lease.released:
                return {"released": False, "background": []}
            lease.released = True
            if self._held.get(lease.key) is lease:
                self._held.pop(lease.key, None)
            self._unlink_if(lease.key, lease.holder.get("job_id"))
        return {"released": True, "reason": reason, "background": _background_alive(lease.root)}

    def status(self, root: str | Path) -> dict | None:
        """Titular actual de `root` (None = libre). No recupera nada: solo mira."""
        key = lease_key(root)
        with self._lock:
            cur = self._held.get(key)
            if cur is not None and _safe_alive(cur):
                return _public(cur.holder, cur.title)
            d = self._read(key)
            if d is not None and d.get("pid") != os.getpid() and _pid_alive(d.get("pid")):
                return _public(d)
        return None

    def release_all(self, reason: str = "shutdown") -> int:
        """Al cerrar: suelta todo lo de este proceso (los trabajos ya se cancelaron)."""
        with self._lock:
            leases = list(self._held.values())
        return sum(1 for le in leases if self.release(le, reason)["released"])


def _safe_alive(lease: Lease) -> bool:
    try:
        return bool(lease.alive())
    except Exception:                                          # noqa: BLE001 — si no se sabe, se considera vivo: nunca se quita a un titular vivo
        return True


def _background_alive(root: str) -> list[dict]:
    try:
        from app.execution import background
        return [{"id": p["id"], "port": p.get("port")} for p in background.listing(str(root)) if p.get("alive")]
    except Exception:                                          # noqa: BLE001
        return []


_MANAGERS: dict[str, LeaseManager] = {}
_MLOCK = threading.Lock()


def manager_for(data_dir: str | Path) -> LeaseManager:
    key = str(Path(data_dir).resolve())
    with _MLOCK:
        m = _MANAGERS.get(key)
        if m is None:
            m = _MANAGERS[key] = LeaseManager(data_dir)
        return m


# ── arranque de trabajos (routes/agent.py: start_job_body) ────────────────────
_SLOT: contextvars.ContextVar[dict | None] = contextvars.ContextVar("andromeda_folder_lease_slot", default=None)


def guard_start(fn):
    """Si el arranque falla DESPUÉS de reservar (400, 404, 409 de un gancho…), la reserva se suelta. Una vez arrancado, el
    trabajo es su dueño y la suelta al terminar (JobManager)."""
    @functools.wraps(fn)
    async def wrapper(request, body: dict, resume_id: str | None = None):
        slot: dict = {}
        tok = _SLOT.set(slot)
        try:
            return await fn(request, body, resume_id)
        finally:
            _SLOT.reset(tok)
            if slot.get("lease") is not None and not slot.get("started"):
                slot["lease"].release("start_failed")
    return wrapper


def take_for_job(data_dir, root, body: dict, msgs, *, mode: str, job_id: str, conv: str, folder: str = ""):
    """Reserva `root` si el trabajo escribe (modo act y permisos distintos de plan). Devuelve la reserva, None (solo
    lectura) o la respuesta 409 `err.folder_busy`."""
    perm = str(body.get("permission_mode") or "ask")
    if mode != "act" or perm == "plan":
        return None
    ult = next((m for m in reversed(msgs or []) if isinstance(m, dict) and m.get("role") == "user"), None) or {}
    title = ult.get("content") if isinstance(ult.get("content"), str) else ""
    try:
        lease = manager_for(data_dir).acquire(root, job_id=job_id, mode=perm, conv=conv, title=title,
                                              origin="thread" if body.get("thread_id") else "job", incognito=bool(body.get("incognito")))
    except FolderBusy as busy:
        return busy_response(busy.holder, folder)
    slot = _SLOT.get()
    if slot is not None:
        slot["lease"] = lease
    return lease


def mark_started(lease) -> None:
    slot = _SLOT.get()
    if lease is not None and slot is not None:
        slot["started"] = True


def folder_busy(fid: str) -> bool:
    """¿La carpeta registrada `fid` tiene ya una tarea que escribe? (hilos de Code). Si no se puede saber: False (decide el arranque)."""
    try:
        from app.code.folders import FolderRegistry
        from app.platform_support import paths
        return manager_for(paths.data_dir()).status(FolderRegistry(paths.data_dir()).resolve(fid)) is not None
    except Exception:                                          # noqa: BLE001
        return False


def status_json(data_dir: str | Path, root: str | Path) -> dict:
    """GET /api/code/folders/{fid}/lease: {busy, holder: {job_id, title, mode, origin, started, same_app}}. El título solo
    existe si el titular es de esta app y no es incógnito; nunca se guarda en disco."""
    holder = manager_for(data_dir).status(root)
    return {"busy": holder is not None, "holder": holder}


def busy_response(holder: dict, folder: str = ""):
    """409 `err.folder_busy` con el titular y las dos salidas (esperar o trabajar en un worktree nuevo)."""
    from fastapi.responses import JSONResponse
    return JSONResponse(status_code=409, content={"error": True, "error_key": "err.folder_busy", "holder": holder, "folder": folder,
                                                  "options": ["wait", "worktree"],
                                                  "worktree": f"POST /api/code/folders/{folder}/worktrees" if folder else None})


__all__ = ["FolderBusy", "Lease", "LeaseManager", "busy_response", "lease_key", "folder_busy", "guard_start", "manager_for", "mark_started", "status_json", "take_for_job"]
