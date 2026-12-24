"""core/coordinator/continuity.py — PMN-015: continuidad LOCAL honesta (suspender, reanudar, trabajo programado, equipo despierto).

Una app local no sigue trabajando con el equipo dormido ni con la app cerrada: aquí se persiste un checkpoint y una hora de
elegibilidad, se explica que se PAUSA al suspender/salir y se reanuda con reconciliación idempotente.
  · `suspend`/`resume`: `resume` caduca leases, deja los runs vivos en `interrupted` (RunStore) y NUNCA relanza lo `unknown`: lo que
    tiene efectos con resultado incierto se lista para reconciliar (`reconcile_task`, persona). Llamarlo dos veces no duplica nada.
  · Programación opt-in por proyecto sobre `core.schedules.ScheduleStore` (no hay otro scheduler). Política de «perdidos»: `skip`
    o `propose` (UNA propuesta de reanudación por ocurrencia); jamás se repiten los ticks perdidos en ráfaga.
  · Mantener el equipo despierto: AQUÍ SOLO está el contrato y el estado (por tarea elegida, palanca visible, liberación garantizada).
    El inhibidor real es nativo (macOS/Windows) y se inyecta como `backend`; no se implementa en este módulo.
"""
from __future__ import annotations

import time
from datetime import datetime

from app.agent.mas_plan import HUMAN_CHANNELS
from app.control_plane import schedule_store as schedules
from app.control_plane.project_coordination.coordinator import CoordinatorError, NotHuman

TERMINAL = ("integrated", "cancelled", "failed")
MAX_MISSED_COUNT = 1000


# ── checkpoint, suspender, reanudar ────────────────────────────────────────────────────────────────
def checkpoint(co, *, now: float | None = None) -> dict:
    now = co.store.clock() if now is None else now
    tasks = []
    for t in co.store.task_list():
        if t["state"] != "active":
            continue
        row = co.repo.get(t["id"])
        if row["status"] in TERMINAL:
            continue
        tasks.append({"id": t["id"], "project_id": t["project_id"], "status": row["status"], "run_id": t.get("job_id") or t.get("run_id"),
                      "eligible_at": now if row["status"] == "pending" else None,
                      "uncertain_effects": [e["idem_key"] for e in co.repo.uncertain_effects(t["id"])]})
    cp = {"ts": now, "tasks": tasks}
    co.store.kv_set("checkpoint", cp)
    if co.run_store is not None:
        for x in tasks:
            if x["run_id"]:
                co.run_store.annotate_checkpoint(x["run_id"], {"coordinator_checkpoint": {"ts": now, "task_status": x["status"]}})
    return cp


def suspend(co, reason: str = "suspend", *, backend=None) -> dict:
    """El equipo se suspende o la app se cierra: se guarda el checkpoint y se PARA el despacho. No finge ejecución."""
    if reason not in ("suspend", "app_exit", "user"):
        raise CoordinatorError("motivo no válido")
    cp = checkpoint(co)
    prev = co.store.kv_get("suspended")
    co.store.kv_set("suspended", prev or {"since": cp["ts"], "reason": reason})
    release_keep_awake(co, "suspend", backend=backend)          # el inhibidor nativo se suelta SIEMPRE al suspender/salir
    return {"suspended": True, "checkpoint": cp, "pending": pending_on_close(co),
            "note": "Con el equipo suspendido o la app cerrada el trabajo se pausa: no continúa en segundo plano."}


def pending_on_close(co) -> list[dict]:
    """Lo que quedaría pendiente si se cierra ahora (para mostrarlo antes de salir): nada se da por hecho."""
    out = []
    for t in co.store.task_list():
        if t["state"] == "proposed":
            out.append({"task_id": t["id"], "status": "proposed", "title": t["title"]})
        elif t["state"] == "active":
            st = co.repo.get(t["id"])["status"]
            if st not in TERMINAL:
                out.append({"task_id": t["id"], "status": st, "title": t["title"]})
    return out


def resume(co) -> dict:
    """Reanuda con reconciliación. Idempotente: sin una suspensión previa no hace nada."""
    sus = co.store.kv_get("suspended")
    if not sus:
        return {"resumed": False, "already": True, "needs_reconcile": needs_reconcile(co)}
    expired = co.repo.expire_leases()                                           # lo que seguía «vivo» pasa a unknown, nunca a pending
    interrupted = co.run_store.recover_after_restart() if co.run_store is not None else 0
    co.store.kv_set("suspended", None)
    plan = {"resumed": True, "since": sus.get("since"), "leases_expired": expired, "runs_interrupted": interrupted,
            "eligible": [x["id"] for x in checkpoint(co)["tasks"] if x["status"] == "pending"], "needs_reconcile": needs_reconcile(co),
            "relaunched": []}                                                    # contrato: jamás se relanza una acción unknown
    return plan


def needs_reconcile(co) -> list[dict]:
    out = []
    for t in co.store.task_list():
        if t["state"] != "active":
            continue
        if co.repo.get(t["id"])["status"] == "unknown":
            out.append({"task_id": t["id"], "uncertain_effects": [e["idem_key"] for e in co.repo.uncertain_effects(t["id"])]})
    return out


def reconcile_task(co, task_id: str, outcome: str, *, approved_by: str, via: str, result_ref: str | None = None) -> str:
    if approved_by != "human" or via not in HUMAN_CHANNELS:
        raise NotHuman("reconciliar un resultado incierto lo decide una persona tras comprobarlo")
    return co.repo.reconcile(task_id, outcome, result_ref)


# ── trabajo programado (sobre ScheduleStore) ──────────────────────────────────────────────────────
def enable_schedule(co, pid: str, schedule_id: str, *, policy: str = "skip", approved_by: str, via: str) -> dict:
    """Opt-in por proyecto. La tarea programada queda con `missed=skip` en el almacén: lo perdido lo decide ESTA política (una vez)."""
    if approved_by != "human" or via not in HUMAN_CHANNELS:
        raise NotHuman("programar trabajo de un proyecto lo activa una persona")
    if policy not in ("skip", "propose"):
        raise CoordinatorError("missed-run policy: skip | propose")
    if not co.is_enabled(pid):
        raise CoordinatorError("el proyecto no usa «Coordinar proyecto»")
    cfg = co.store.kv_get("project_schedules", {})
    cfg[schedule_id] = {"project_id": pid, "policy": policy}
    co.store.kv_set("project_schedules", cfg)
    return cfg[schedule_id]


def missed_count(task: dict, now: datetime) -> int:
    """Ocurrencias previstas entre `next_run` y `now` (tope MAX_MISSED_COUNT). Solo informa: NO se ejecutan."""
    if not task.get("next_run"):
        return 0
    cur = datetime.fromisoformat(task["next_run"])
    if cur > now:
        return 0
    n = 0
    probe = {**task, "last_run": task["next_run"]}
    while cur <= now and n < MAX_MISSED_COUNT:
        n += 1
        nxt = schedules.next_run(probe, cur)
        if nxt is None or nxt <= cur:
            break
        cur, probe = nxt, {**probe, "last_run": nxt.isoformat()}
    return n


def catchup(co, sched_store: schedules.ScheduleStore, now: datetime) -> list[dict]:
    """Al arrancar/reanudar: por cada programación opt-in con ocurrencias perdidas, UNA acción (saltar o proponer UNA reanudación) y la
    próxima ejecución se recalcula hacia delante. Nunca ejecuta lo perdido ni lo repite en ráfaga."""
    out = []
    for sid, cfg in (co.store.kv_get("project_schedules", {}) or {}).items():
        t = sched_store.get(sid)
        if not t or not t["enabled"] or not co.is_enabled(cfg["project_id"]):
            continue
        n = missed_count(t, now)
        if n == 0:
            continue
        action, task_id = "skipped", None
        if cfg["policy"] == "propose":
            text = f"Reanudar «{t['title']}»: se perdieron {n} ejecuciones programadas [{sid}:{t['next_run']}]"
            from app.control_plane.project_coordination.store import text_hash
            prev = co.store.inbox_find(cfg["project_id"], text_hash(text))
            if prev is None:
                import hashlib
                task_id = "ct-" + hashlib.sha256(f"{sid}{t['next_run']}".encode()).hexdigest()[:12]
                co.store.task_add({"id": task_id, "project_id": cfg["project_id"], "title": text[:80], "goal": t["prompt"], "state": "proposed"})
                co.store.inbox_add("in-" + task_id[3:], cfg["project_id"], text, "propose_task", task_id)
            else:
                task_id = prev["task_id"]
            action = "proposed"
        nxt = schedules.next_run({**t, "last_run": None}, now) if t["kind"] != "once" else None
        if nxt is not None:
            sched_store._set_next(sid, nxt)
        out.append({"schedule_id": sid, "project_id": cfg["project_id"], "missed": n, "action": action, "task_id": task_id,
                    "next_run": nxt.isoformat() if nxt else None})
    return out


# ── equipo despierto: contrato y estado (el inhibidor real es nativo) ───────────────────────────────
def keep_awake_state(co) -> dict:
    s = co.store.kv_get("keep_awake") or {}
    return {"requested": bool(s.get("task_id")), "task_id": s.get("task_id"), "active": bool(s.get("active")), "since": s.get("since"),
            "released_reason": s.get("released_reason"), "visible_toggle": True, "native_backend": "inyectado (no implementado aquí)"}


def request_keep_awake(co, task_id: str, *, approved_by: str, via: str, backend=None) -> dict:
    """Solo para UNA tarea elegida por una persona, mientras esa tarea trabaje. `backend`: objeto nativo con acquire()/release()."""
    if approved_by != "human" or via not in HUMAN_CHANNELS:
        raise NotHuman("mantener el equipo despierto lo activa una persona (palanca visible)")
    t = co.store.task_get(task_id)
    if t is None or t["state"] != "active" or co.repo.get(task_id)["status"] in TERMINAL:
        raise CoordinatorError("la tarea no está activa")
    active = False
    if backend is not None:
        try:
            backend.acquire()
            active = True
        except Exception:                                                        # noqa: BLE001 — sin inhibidor: se anota, no se finge
            active = False
    co.store.kv_set("keep_awake", {"task_id": task_id, "active": active, "since": time.time()})
    return keep_awake_state(co)


def release_keep_awake(co, reason: str, *, backend=None) -> bool:
    s = co.store.kv_get("keep_awake") or {}
    if not s.get("task_id"):
        return False
    if backend is not None:
        try:
            backend.release()
        except Exception:                                                        # noqa: BLE001 — soltar es best effort pero el estado SIEMPRE se limpia
            pass
    co.store.kv_set("keep_awake", {"task_id": None, "active": False, "released_reason": reason, "since": None})
    return True


def sync_keep_awake(co, *, backend=None) -> bool:
    """Libera si la tarea elegida ya no trabaja (terminal, desconocida, inexistente). Se llama tras cada cambio de estado y al salir."""
    s = co.store.kv_get("keep_awake") or {}
    tid = s.get("task_id")
    if not tid:
        return False
    try:
        st = co.repo.get(tid)["status"]
    except Exception:                                                            # noqa: BLE001
        st = None
    if st is None or st in TERMINAL or st in ("unknown", "produced", "verified", "pending", "blocked"):
        return release_keep_awake(co, f"task_{st or 'missing'}", backend=backend)
    return False
