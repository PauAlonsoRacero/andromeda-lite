"""jobs.py — trabajos asíncronos con progreso y cancelación cooperativa (§4.2)."""
from __future__ import annotations

import asyncio
import json
import threading
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path

from app.harness.query_loop import AgentResult, CancelFlag
from app.platform_support.paths import data_dir as default_data_dir

_MAX_JOBS = 50
APPROVAL_TIMEOUT = 600.0


def approval_ttl() -> float:
    """Caducidad de una solicitud de aprobación (s). Por defecto APPROVAL_TIMEOUT; ANDROMEDA_APPROVAL_TTL_S la cambia (30 s – 7 días)."""
    import os
    try:
        return min(7 * 86400.0, max(30.0, float(os.environ.get("ANDROMEDA_APPROVAL_TTL_S") or APPROVAL_TIMEOUT)))
    except ValueError:
        return APPROVAL_TIMEOUT


@dataclass
class Job:
    id: str
    status: str = "running"           # running | done | cancelled | error
    events: list[dict] = field(default_factory=list)
    result: dict | None = None
    error: str | None = None
    checkpoint: int | None = None
    created: float = field(default_factory=time.time)
    cancel: CancelFlag = field(default_factory=CancelFlag)
    task: asyncio.Task | None = None
    audit: list = field(default_factory=list)       # registro lo mostrado vs lo ejecutado
    pending: dict = field(default_factory=dict)     # id de aprobación → Future[bool]
    meta: dict = field(default_factory=dict)        # model, base, task: lo que necesita la pregunta lateral
    asides: int = 0
    aside_busy: bool = False
    ended: float | None = None                      # NEW-47: fin medido (para el tiempo de la consola)
    durable: object | None = None                   # AND-103: RunStore donde persistir las solicitudes (None = solo en memoria)
    fp_locks: dict = field(default_factory=dict)    # id (= huella) → Lock: dos llamadas idénticas en paralelo se aprueban una a una
    suspended: bool = False                         # AND-103: cierre limpio con solicitud durable vigente: queda reanudable (no cancelled)
    lease: object | None = None                     # ACC-03: reserva de la carpeta si el trabajo escribe (se suelta al terminar por cualquier camino)

    def _persist(self, req, ttl: float) -> dict | None:
        """AND-103: guarda la solicitud (herramienta, ruta, hash de args, caducidad) en el RunStore. Nunca rompe el trabajo."""
        st = self.durable
        if st is None or (isinstance(self.meta, dict) and self.meta.get("incognito")):
            return None
        from app.agent.mas_tasks import approval_args_hash
        try:
            return st.request_approval(
                self.id, req.id, tool=req.tool, args_hash=approval_args_hash(req.tool, req.args), ttl=ttl,
                decision_path=f"/jobs/{self.id}/approve", project_id=(self.meta or {}).get("project_id"),
                payload={"tool": req.tool, "args": req.args, "preview": str(req.preview)[:600], "reason": req.reason,
                         "fingerprint": req.fingerprint})
        except Exception:                                   # noqa: BLE001 — la persistencia es ayuda: sin ella, espera en memoria
            return None

    async def approver(self, req) -> bool:
        """Pausa el trabajo hasta que el usuario apruebe o rechace (o cancele / pase el tiempo). AND-103: la solicitud queda en el
        RunStore (sobrevive a un reinicio) y una aprobación ya concedida para esta MISMA acción se consume una sola vez."""
        lock = self.fp_locks.setdefault(req.id, asyncio.Lock())
        async with lock:                                # el id sigue siendo la huella (contrato): se serializa en vez de pisar el Future
            return await self._approver(req)

    async def _approver(self, req) -> bool:
        import os
        if (isinstance(self.meta, dict) and self.meta.get("unattended")) or os.environ.get("ANDROMEDA_DENY_INSTEAD_OF_PROMPTING") == "1":
            req.extra["note"] = "ejecución desatendida: se deniega sin preguntar"       # CC-09: nada queda esperando a una persona que no está
            return False
        ttl = approval_ttl()
        rec = self._persist(req, ttl)
        if rec is not None and rec["status"] == "approved":     # reanudación: la persona ya aprobó exactamente esta acción
            from app.agent.mas_tasks import approval_args_hash
            got = self.durable.claim_approved(self.id, req.id, approval_args_hash(req.tool, req.args))
            if got["ok"]:
                req.extra["scope"] = "session" if got["approval"].get("scope") == "session" else "once"
                return True
        fut = asyncio.get_running_loop().create_future()
        self.pending[req.id] = fut
        self.status = "waiting_approval"
        try:
            r = await asyncio.wait_for(fut, ttl)
            allow = bool(r.get("allow")) if isinstance(r, dict) else bool(r)
            if rec is not None:                           # una aprobación vale UNA vez: se consume; un «no» (o cancelar) queda cerrado
                from app.agent.mas_tasks import approval_args_hash
                if allow:
                    allow = self.durable.claim_approved(self.id, req.id, approval_args_hash(req.tool, req.args))["ok"]
                else:
                    self.durable.decide_approval(self.id, req.id, False)
            if isinstance(r, dict):                       # CODE-05: alcance («una vez» | «sesión») y motivo si se deniega
                req.extra["scope"] = "session" if r.get("scope") == "session" else "once"
                req.extra["note"] = str(r.get("note") or "")[:300]
            return allow
        except asyncio.TimeoutError:
            if rec is not None:
                self.durable.expire_approval(self.id, req.id)
            return False
        finally:
            self.pending.pop(req.id, None)
            if self.status == "waiting_approval" and not self.pending:       # con otras aprobaciones en espera sigue «esperando»
                self.status = "running"


ACTIVE = ("running", "waiting_approval")


def summarize(job: Job) -> dict:
    """CODE-08: lo que ve el panel de tareas de un trabajo. En incógnito no lleva el texto de la tarea."""
    m = job.meta if isinstance(job.meta, dict) else {}
    incog = bool(m.get("incognito"))
    rounds = sum(1 for e in job.events if e.get("type") == "assistant")
    subs = sum(1 for e in job.events if e.get("type") == "subagent_start" or (e.get("type") == "tool" and e.get("name") == "explore"))
    return {"id": job.id, "status": job.status, "title": "" if incog else str(m.get("task", ""))[:120].strip(),
            "conv": m.get("conv"), "created": job.created, "checkpoint": job.checkpoint,
            "budget": {"max_rounds": m.get("max_rounds"), "rounds": rounds},
            "subtasks": subs, "pending_approvals": len(job.pending), "cancellable": job.status in ACTIVE,
            "error": job.error if job.status == "error" else None, "incognito": incog, "ended": job.ended}


class JobJournal:
    """Diario en disco de los trabajos (sin incógnito): tras reiniciar, lo que estaba en curso aparece como «interrumpido»."""
    MAX = 50

    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def load(self) -> list[dict]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        out = []
        for d in data.get("jobs", []) if isinstance(data, dict) else []:
            if not isinstance(d, dict) or not d.get("id"):
                continue
            if d.get("status") in ACTIVE:
                d = {**d, "status": "interrupted", "cancellable": False, "pending_approvals": 0}
            out.append(d)
        return out

    def write(self, items: list[dict]) -> None:
        items = [i for i in items if not i.get("incognito")]
        items = sorted(items, key=lambda i: i.get("created", 0), reverse=True)[:self.MAX]
        if not items:
            return
        from app.platform_support.fsutil import atomic_write_json
        atomic_write_json(self.path, {"jobs": items})


class JobManager:
    def __init__(self, journal: JobJournal | None = None) -> None:
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()
        self._journal = journal
        self._store = None                                    # AND-103: RunStore (attach_store)
        self._past: dict[str, dict] = {d["id"]: d for d in journal.load()} if journal else {}

    def attach_store(self, store) -> None:
        """AND-103: activa la pausa durable (los trabajos nuevos y las aprobaciones tras reiniciar usan este RunStore)."""
        if store is not None:
            self._store = store

    def save(self, job: Job) -> None:
        """Guarda el estado del trabajo en el diario (lo llama la ruta tras fijar meta y al terminar)."""
        if self._journal is None:
            return
        cur = summarize(job)
        if cur["incognito"]:
            return
        self._past[job.id] = cur
        # El diario ya limita el historial en disco. No acumular todos los resúmenes en RAM.
        # Mantener trabajos vivos e interrumpidos que aún pueden reanudarse.
        if len(self._past) > JobJournal.MAX:
            completed = [item for item in self._past.values()
                         if item.get("status") in ("done", "cancelled", "error") and not item.get("pending_approvals")]
            if len(completed) > JobJournal.MAX:
                completed.sort(key=lambda item: item["created"], reverse=True)
                for item in completed[JobJournal.MAX:]:
                    self._past.pop(item["id"], None)
        try:
            self._journal.write(list(self._past.values()))
        except OSError:
            pass                                              # el diario es ayuda de recuperación, nunca rompe un trabajo

    def _waiting(self) -> dict:
        try:
            return self._store.waiting_counts() if self._store is not None else {}
        except Exception:                                     # noqa: BLE001 — la lista nunca falla por el almacén
            return {}

    def list(self, active_only: bool = False) -> list[dict]:
        out = {i: summarize(j) for i, j in self._jobs.items()}
        waiting = self._waiting()
        for i, d in self._past.items():
            out.setdefault(i, d)
        for i, d in list(out.items()):
            if d.get("status") in ("interrupted", "cancelled") and waiting.get(i):
                # AND-103: «interrumpido con aprobación pendiente» (cierre limpio o caída; se reanuda al aprobar; rechazar lo cierra).
                # Se decide por la solicitud VIGENTE del RunStore, no por el estado que dejó el diario.
                out[i] = {**d, "status": "interrupted", "pending_approvals": waiting[i], "interrupted_reason": "approval_pending",
                          "resumable": True}
        items = sorted(out.values(), key=lambda d: d.get("created", 0), reverse=True)
        return [d for d in items if d.get("cancellable")] if active_only else items

    def start(self, factory: Callable[[Job], Awaitable[AgentResult]], checkpoint: int | None = None,
              job_id: str | None = None, lease=None) -> Job:
        """`job_id`: AND-103, reanudar un run con su MISMO id (así encuentra su solicitud aprobada en el RunStore).
        `lease`: ACC-03, reserva de la carpeta ya tomada; desde aquí su vida es la del trabajo y se suelta al terminar."""
        job = Job(id=job_id or uuid.uuid4().hex[:12], checkpoint=checkpoint, durable=self._store)
        if lease is not None:
            job.lease = lease
            lease.bind(job.id, lambda: job.status in ACTIVE and not (job.task is not None and job.task.done()))
        with self._lock:
            self._jobs[job.id] = job
            for old in sorted((j for j in self._jobs.values() if j.status not in ("running", "waiting_approval")), key=lambda j: j.created)[:max(
                    0, len(self._jobs) - _MAX_JOBS)]:
                self._jobs.pop(old.id, None)

        async def runner():
            try:
                await _run()
            finally:
                job.ended = job.ended or time.time()
                self._release_lease(job)
                if job.status not in ACTIVE:
                    self.save(job)
                    self._finish_run(job)

        async def _run():
            try:
                res = await factory(job)
                job.result = {"text": res.text, "rounds": res.rounds, "hit_limit": res.hit_limit,
                              "stop_reason": getattr(res, "stop_reason", None)}
                job.status = "cancelled" if res.cancelled else "done"
            except asyncio.CancelledError:
                if not job.suspended:
                    job.status = "cancelled"
                raise
            except Exception as exc:                          # noqa: BLE001
                from app.providers.inference_backend import OllamaRequestError
                job.status, job.error = "error", (str(exc) if isinstance(exc, OllamaRequestError) else f"{type(exc).__name__}: {exc}")
                import traceback

                from app.observability import diagnostics as _dg
                _dg.log("agente", "el trabajo terminó con ERROR", detail=traceback.format_exc(), data={"job": job.id}, level="error")
            # El finally de runner guarda una vez, con ended y la carpeta ya liberada.
        job.task = asyncio.get_running_loop().create_task(runner())
        return job

    @staticmethod
    def _release_lease(job: Job) -> None:
        """ACC-03: suelta la reserva de la carpeta (idempotente). Los procesos en segundo plano que siguen vivos se informan."""
        le = job.lease
        if le is None:
            return
        try:
            r = le.release("job_" + str(job.status))
        except Exception:                                     # noqa: BLE001 — soltar nunca rompe el cierre del trabajo
            return
        if r.get("released") and r.get("background"):
            job.events.append({"type": "folder_released", "background": r["background"]})

    def _finish_run(self, job: Job) -> None:
        """Estado terminal del run `kind="agent"` en el RunStore (done→completed, error→failed, cancelled). Un job suspendido
        (cierre limpio con aprobación vigente) NO se cierra: se reanuda. Nunca rompe."""
        st = self._store or job.durable
        est = {"done": "completed", "error": "failed", "cancelled": "cancelled"}.get(job.status)
        if st is None or est is None or job.suspended or not hasattr(st, "finish_run"):
            return
        try:
            st.finish_run(job.id, est, "" if est == "completed" else (job.error or est)[:60])
        except Exception:                                     # noqa: BLE001
            pass

    def get(self, job_id: str) -> Job | None:
        return self._jobs.get(job_id)

    def poll(self, job_id: str, after: int = 0) -> dict | None:
        job = self._jobs.get(job_id)
        if job is None:
            return None
        after = max(0, after)
        return {"id": job.id, "status": job.status, "events": job.events[after:], "next": len(job.events),
                "result": job.result, "error": job.error, "checkpoint": job.checkpoint,
                "audit": job.audit}

    def cancel(self, job_id: str) -> bool:
        job = self._jobs.get(job_id)
        if job is None or job.status not in ("running", "waiting_approval"):
            return False
        job.cancel.set()                    # cooperativo: entre rondas y entre llamadas
        for fut in list(job.pending.values()):
            if not fut.done():
                fut.set_result(False)       # una aprobación pendiente no bloquea la cancelación
        # CORE-08: si la parada cooperativa no llega a tiempo (un stream de Ollama o una herramienta MCP larga en curso),
        # se corta la tarea: el CancelledError cierra el stream HTTP, manda notifications/cancelled al servidor MCP y
        # mata el árbol del comando (P72). Así cancelar termina en un tiempo acotado (CANCEL_GRACE_S).
        task = getattr(job, "task", None)
        if task is not None and not task.done():
            from app.platform_support import timeouts as _to
            try:
                loop = asyncio.get_running_loop()
                loop.call_later(_to.get("CANCEL_GRACE_S"), lambda: task.done() or task.cancel())
            except RuntimeError:            # sin bucle (llamada síncrona): se corta ya
                task.cancel()
        return True

    def cancel_all(self) -> int:
        """Interruptor de emergencia (18.3): cancela todas las tareas en curso. Devuelve cuántas."""
        return sum(1 for jid in list(self._jobs) if self.cancel(jid))

    def shutdown(self) -> int:
        """NEW-48: al cerrar el servicio no queda ninguna tarea viva. Cancela como cancel_all y además corta ya la tarea
        asyncio (sin esperar la gracia: el bucle se va a cerrar). El diario las deja como «cancelled», salvo AND-103: un job con
        solicitud de aprobación vigente en el RunStore queda «interrumpido» y reanudable (no se deniega la solicitud). Devuelve cuántas."""
        n = 0
        waiting = self._waiting()
        for job in list(self._jobs.values()):
            if job.status not in ACTIVE:
                continue
            if waiting.get(job.id):
                job.suspended = True                          # no se resuelve la aprobación como «no»: sigue vigente en el RunStore
                job.cancel.set()
                job.status = "interrupted"
            else:
                self.cancel(job.id)
                job.status = "cancelled"
            task = getattr(job, "task", None)
            if task is not None and not task.done():
                task.cancel()
            job.ended = job.ended or time.time()
            self._release_lease(job)                          # ACC-03: el bucle se cierra; el `finally` del trabajo puede no llegar a correr
            self.save(job)
            n += 1
        return n

    def approve(self, job_id: str, req_id: str, allow: bool, scope: str = "once", note: str = "", args_hash: str | None = None) -> bool:
        return bool(self.approve_ex(job_id, req_id, allow, scope, note, args_hash)["ok"])

    def approve_ex(self, job_id: str, req_id: str, allow: bool, scope: str = "once", note: str = "", args_hash: str | None = None) -> dict:
        """Decide una solicitud. {ok, state}: approved | denied | duplicate (idempotente: no se ejecuta dos veces) | expired | mismatch
        (`args_hash` ≠ la acción pedida: invalida) | unknown. Con RunStore la decisión se persiste ANTES de despertar al trabajo; tras
        un reinicio (sin trabajo vivo) queda decidida y un rechazo cierra el run con estado explícito."""
        job = self._jobs.get(job_id)
        fut = job.pending.get(req_id) if job else None
        live = fut is not None and not fut.done()
        st = self._store or (getattr(job, "durable", None) if job else None)
        res = None
        if st is not None:
            try:
                if st.get_approval(job_id, req_id) is not None:
                    res = st.decide_approval(job_id, req_id, allow, args_hash=args_hash, scope=scope, note=note, close_on_deny=not live)
            except Exception:                                 # noqa: BLE001
                res = None
        if res is not None:
            if res["state"] in ("expired", "mismatch", "invalidated") and live:
                fut.set_result(False)                         # sin permiso: el trabajo recibe «denegado»
            elif res["state"] in ("approved", "denied") and live:
                fut.set_result({"allow": bool(allow), "scope": scope, "note": note})
            return res
        if not live:
            return {"ok": False, "state": "unknown", "allow": None}
        fut.set_result({"allow": bool(allow), "scope": scope, "note": note})
        return {"ok": True, "state": "approved" if allow else "denied", "allow": bool(allow)}


def jobs_for(app, *, data_dir: Path | None = None) -> JobManager:
    state = app.state
    manager = getattr(state, "agent_jobs", None)
    if manager is None:
        journal = JobJournal((data_dir or default_data_dir()) / "jobs_journal.json")
        manager = state.agent_jobs = JobManager(journal=journal)
    store = getattr(state, "run_store", None)
    if store is not None and getattr(manager, "attach_store", None):
        manager.attach_store(store)
    return manager
