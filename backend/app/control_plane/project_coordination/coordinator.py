"""core/coordinator/coordinator.py — PMN-011: coordinador persistente sobre TaskRepository + RunStore.

  · OPT-IN por proyecto (`enable`). Sin activar, `submit` se rechaza: el chat normal no cambia.
  · `submit`: clasifica (answer_here | continue_thread | propose_task). Dos mensajes iguales no duplican trabajo (misma huella de texto).
    Proponer NO ejecuta: la tarea queda `proposed` hasta que una PERSONA la acepta por un canal de interfaz (`accept_proposal`).
  · Al aceptar se persiste el snapshot de contexto (huellas, sin texto) y se da de alta la tarea en `TaskRepository`
    (dependencias, recursos propios, política = huella de seguridad del snapshot).
  · `dispatch`: scheduler determinista = `TaskRepository.claim` (orden de alta, dependencias verificadas, recursos libres y
    `max_active` — UNA generación local activa por defecto, global a todos los proyectos). No hay otro scheduler.
  · Un mensaje al coordinador (incluso «apruébalo») es un DATO: no toca aprobaciones. Estas solo pasan por RunStore.decide_approval /
    PermissionEngine / mas_plan.ScopeApprovals, y este módulo no las expone.
"""
from __future__ import annotations

import hashlib
import re
import uuid
from pathlib import Path

from app.agent.mas_plan import HUMAN_CHANNELS
from app.agent.mas_tasks import TaskError, TaskRepository, input_digest
from app.control_plane.project_coordination import classifier
from app.control_plane.project_coordination.store import CoordinatorStore, text_hash

OPEN_REPO = ("pending", "claimed", "running", "produced", "verified", "blocked", "unknown")


def group_run(pid: str) -> str:
    """run_id con el que las tareas de un proyecto se dan de alta en TaskRepository: las dependencias solo existen dentro del mismo run
    de equipo, y revocar/cancelar ese grupo corta todo el proyecto. El run del worker (RunStore) es otro: `ctasks.run_id`."""
    return "coord:" + str(pid)


class CoordinatorError(Exception):
    pass


class CoordinatorOff(CoordinatorError):
    """El proyecto no activó «Coordinar proyecto»."""


class NotHuman(CoordinatorError):
    """La aceptación/verificación debe venir de una persona por la interfaz."""


def _default_snapshot(pid: str) -> dict:
    from app.harness import instruction_context as ic
    return ic.snapshot_for_run(pid, mode="agent")


def compact_snapshot(snap: dict) -> dict:
    """Lo que se persiste del snapshot: versión, hash, huella de seguridad y huellas por sección. Nunca texto."""
    return {"contract_version": snap.get("contract_version"), "project_id": snap.get("project_id"), "project_revision": snap.get("project_revision"),
            "hash": snap.get("hash"), "security_fingerprint": snap.get("security_fingerprint", ""), "warnings": list(snap.get("warnings") or []),
            "sections": [{"layer": s.get("layer"), "source": s.get("source"), "sha": s.get("sha"), "included": bool(s.get("included")),
                          "truncated": bool(s.get("truncated")), "tokens": s.get("tokens")} for s in (snap.get("sections") or [])]}


class Coordinator:
    def __init__(self, store: CoordinatorStore, repo: TaskRepository, run_store=None, *, snapshot_fn=None, data_dir: str | Path | None = None) -> None:
        self.store, self.repo, self.run_store = store, repo, run_store
        self.snapshot_fn = snapshot_fn or _default_snapshot
        self._data_dir = Path(data_dir) if data_dir else None

    @property
    def data_dir(self) -> Path:
        if self._data_dir is not None:
            return self._data_dir
        from app.platform_support import paths
        return paths.data_dir()

    # ── modo opt-in ─────────────────────────────────────────────────────────
    def enable(self, pid: str, on: bool = True, goal: str | None = None) -> dict:
        return self.store.set_enabled(pid, on, goal)

    def is_enabled(self, pid: str) -> bool:
        return self.store.project(pid)["enabled"]

    # ── bandeja ─────────────────────────────────────────────────────────────
    def _open_tasks(self, pid: str) -> list[dict]:
        out = []
        for t in self.store.task_list(pid):
            if t["state"] == "proposed":
                out.append(t)
            elif t["state"] == "active":
                try:
                    st = self.repo.get(t["id"])["status"]
                except TaskError:
                    continue
                if st in OPEN_REPO:
                    out.append(t)
        return out

    def submit(self, pid: str, text: str) -> dict:
        """Clasifica y persiste. Idempotente por texto: repetir el mismo mensaje devuelve el mismo resultado con `duplicate`."""
        if not self.is_enabled(pid):
            raise CoordinatorOff("el modo «Coordinar proyecto» no está activado para este proyecto")
        text = str(text or "").strip()
        if not text:
            raise CoordinatorError("mensaje vacío")
        h = text_hash(text)
        prev = self.store.inbox_find(pid, h)
        if prev is not None:
            return {"inbox_id": prev["id"], "kind": prev["kind"], "task_id": prev["task_id"], "duplicate": True}
        c = classifier.classify(text, self._open_tasks(pid))
        entry = "in-" + hashlib.sha256(f"{pid}\x00{h}".encode()).hexdigest()[:12]
        task_id = c.get("task_id")
        if c["kind"] == classifier.CONTINUE:
            self.store.message_add(task_id, text, "followup")             # dato para el hilo; NO una decisión ni una aprobación
        elif c["kind"] == classifier.PROPOSE:
            task_id = "ct-" + entry[3:]
            title = re.sub(r"\s+", " ", text)[:80]
            self.store.task_add({"id": task_id, "project_id": pid, "title": title, "goal": text, "state": "proposed", "inbox_id": entry})
        self.store.inbox_add(entry, pid, text, c["kind"], task_id)
        return {"inbox_id": entry, "kind": c["kind"], "task_id": task_id, "duplicate": False, "reason": c["reason"]}

    # ── aceptar una propuesta → alta en TaskRepository ───────────────────────
    def accept_proposal(self, task_id: str, *, approved_by: str, via: str, deps=None, owned=None, acceptance=None) -> dict:
        if approved_by != "human" or via not in HUMAN_CHANNELS:
            raise NotHuman("una propuesta solo la acepta una persona desde la interfaz (no un mensaje, agente o herramienta)")
        t = self.store.task_get(task_id)
        if t is None:
            raise CoordinatorError("tarea desconocida")
        if t["state"] == "active":
            return t                                                      # idempotente: no se da de alta dos veces
        if t["state"] != "proposed":
            raise CoordinatorError(f"la tarea está {t['state']}")
        deps = list(deps if deps is not None else t["deps"])
        owned = list(owned if owned is not None else t["owned"])
        acc = list(acceptance if acceptance is not None else t["acceptance"])
        snap = compact_snapshot(self.snapshot_fn(t["project_id"]))
        run_id = "cr-" + uuid.uuid4().hex[:12]                            # run del WORKER (RunStore); el repo agrupa por proyecto
        try:
            self.repo.add_task(task_id, group_run(t["project_id"]), deps=deps, owned_resources=owned, project=t["project_id"],
                               input_digest=input_digest(t["goal"]), policy_revision=snap["security_fingerprint"])
        except TaskError as exc:
            raise CoordinatorError(str(exc)) from exc
        self.store.task_update(task_id, state="active", run_id=run_id, snapshot=snap, deps=deps, owned=owned, acceptance=acc)
        return self.store.task_get(task_id)

    def reject_proposal(self, task_id: str, *, approved_by: str, via: str) -> dict:
        if approved_by != "human" or via not in HUMAN_CHANNELS:
            raise NotHuman("solo una persona descarta una propuesta")
        t = self.store.task_get(task_id)
        if t is None or t["state"] != "proposed":
            raise CoordinatorError("no hay propuesta pendiente con ese id")
        self.store.task_update(task_id, state="rejected")
        return self.store.task_get(task_id)

    # ── scheduler determinista ───────────────────────────────────────────────
    def dispatch(self, pid: str | None = None, *, owner: str = "coordinator", ttl: float = 60.0):
        """Reclama la siguiente tarea elegible (UNA generación activa por defecto). None si no hay hueco o no hay elegibles.
        Si hay una suspensión vigente (PMN-015) no se despacha nada."""
        if self.store.kv_get("suspended"):
            return None
        self.repo.expire_leases()
        for t in self.store.task_list(pid):
            if t["state"] != "active" or not self.is_enabled(t["project_id"]):
                continue
            if self.repo.get(t["id"])["status"] != "pending":
                continue
            c = self.repo.claim(owner, task_id=t["id"], ttl=ttl)
            if c is not None:
                return c                                                  # el run del worker lo abre la ruta del agente (bind_job lo enlaza)
            if self.repo.max_active and self._active_count() >= self.repo.max_active:
                return None                                              # el hueco está ocupado: nadie más entra (orden estable)
        return None

    def _active_count(self) -> int:
        n = 0
        for t in self.store.task_list():
            if t["state"] == "active" and self.repo.get(t["id"])["status"] in ("claimed", "running"):
                n += 1
        return n

    def bind_job(self, task_id: str, job_id: str) -> None:
        """Enlaza el job real del agente con la tarea (el tablero lee el estado de ESE run)."""
        self.store.task_update(task_id, job_id=str(job_id)[:80])

    # ── resultado, verificación y aceptación (producido ≠ verificado ≠ aceptado) ──
    def accept_result(self, task_id: str, *, approved_by: str, via: str) -> dict:
        """La persona acepta el resultado frente a los criterios. NO verifica (eso lo hace un verificador) ni integra."""
        if approved_by != "human" or via not in HUMAN_CHANNELS:
            raise NotHuman("el resultado solo lo acepta una persona desde la interfaz")
        t = self.store.task_get(task_id)
        if t is None or t["state"] != "active":
            raise CoordinatorError("tarea no activa")
        st = self.repo.get(task_id)["status"]
        if st not in ("produced", "verified"):
            raise CoordinatorError(f"no hay resultado que aceptar (estado: {st})")
        import time
        self.store.task_update(task_id, accepted=True, accepted_by=approved_by, accepted_ts=time.time())
        return self.store.task_get(task_id)

    def verify_result(self, task_id: str, ok: bool, verifier: str) -> str:
        """Verificación (evidencia/pruebas) por alguien distinto del productor: produced → verified | failed. NO es aceptación."""
        return self.repo.verify(task_id, bool(ok), str(verifier))

    def integrate(self, task_id: str) -> bool:
        """verified + aceptado por una persona → integrated (una vez). Sin aceptación humana no se integra."""
        t = self.store.task_get(task_id)
        if t is None or t["state"] != "active":
            raise CoordinatorError("tarea no activa")
        if not t["accepted"]:
            raise CoordinatorError("falta la aceptación humana del resultado")
        return self.repo.integrate(task_id, self.repo.get(task_id)["fence"])
