"""core/coordinator/board.py — PMN-012: tablero Overview con estados COMPROBABLES y «Esperando por ti».

Todo se DERIVA de lo que ya es fuente de verdad: `TaskRepository` (estado de la tarea, efectos inciertos), `RunStore` (estado del run,
aprobaciones pendientes, eventos medidos) y `CoordinatorStore` (propuestas, aceptación). Nunca del relato del modelo.
Grupos: pending (propuesta) · queued · working · waiting (aprobación o dato) · ready_review · failed · partial · done.
Producido, verificado y aceptado son tres banderas distintas: «terminado» exige integrada + aceptada.
Solo lectura: no aprueba, no concede, no relanza nada.
"""
from __future__ import annotations

GROUPS = ("pending", "queued", "working", "waiting", "ready_review", "failed", "partial", "done")
RUN_TERMINAL_BAD = ("failed", "cancelled")


def _cost(rs, run_id: str | None) -> dict:
    """Coste MEDIDO a partir de `usage.updated`; sin eventos de uso es «unknown» (nunca se inventa)."""
    if rs is None or not run_id:
        return {"known": False}
    pt = ct = 0
    seen = False
    for e in rs.events(run_id):
        if e["type"] == "usage.updated":
            p = e["payload"]
            pt, ct, seen = int(p.get("prompt_tokens") or pt), int(p.get("completion_tokens") or ct), True
    return {"known": True, "prompt_tokens": pt, "completion_tokens": ct} if seen else {"known": False}


def _holders(co, t: dict) -> list[str]:
    from app.agent.mas_tasks import HOLDING, _overlap
    return [o["id"] for o in co.store.task_list() if o["id"] != t["id"] and o["state"] == "active" and o["owned"]
            and co.repo.get(o["id"])["status"] in HOLDING and _overlap(o["owned"], t["owned"])]


def _card(co, t: dict) -> dict:
    repo, rs = co.repo, co.run_store
    base = {"id": t["id"], "title": t["title"], "project_id": t["project_id"], "goal": t["goal"][:300], "deps": t["deps"],
            "acceptance_criteria": t["acceptance"], "run_id": t.get("job_id") or t.get("run_id"), "snapshot_hash": (t.get("snapshot") or {}).get("hash"),
            "produced": False, "verified": False, "accepted": bool(t["accepted"]), "integrated": False,
            "messages": len(co.store.messages(t["id"])), "cost": {"known": False}, "next_block": None}
    if t["state"] == "proposed":
        return {**base, "group": "pending", "status": "proposed",
                "next_block": {"kind": "accept_proposal", "action": {"type": "accept_proposal", "task_id": t["id"]}}}
    row = repo.get(t["id"])
    st = row["status"]
    base.update(status=st, fence=row["fence"], revoked=row["revoked"], cost=_cost(rs, base["run_id"]))
    base["produced"] = st in ("produced", "verified", "integrated")
    base["verified"] = st in ("verified", "integrated")
    base["integrated"] = st == "integrated"
    run = rs.get(base["run_id"]) if (rs is not None and base["run_id"]) else None
    base["run_status"] = run["status"] if run else None
    if st == "cancelled":
        return {**base, "group": "failed", "status": "cancelled"}
    if st == "failed":
        return {**base, "group": "failed"}
    if st == "integrated":
        if t["accepted"]:
            return {**base, "group": "done"}
        return {**base, "group": "ready_review", "next_block": {"kind": "accept_result", "action": {"type": "accept_result", "task_id": t["id"]}}}
    if st in ("produced", "verified"):
        kind = "accept_result" if st == "verified" and not t["accepted"] else ("verify_result" if st == "produced" else "integrate")
        if st == "verified" and t["accepted"]:
            kind = "integrate"
        return {**base, "group": "ready_review", "next_block": {"kind": kind, "action": {"type": kind, "task_id": t["id"]}}}
    if st == "unknown":
        return {**base, "group": "partial", "next_block": {"kind": "reconcile", "action": {"type": "reconcile", "task_id": t["id"],
                "uncertain_effects": [e["idem_key"] for e in repo.uncertain_effects(t["id"])]}}}
    if st == "blocked":
        return {**base, "group": "waiting", "next_block": {"kind": "data", "action": {"type": "provide_data", "task_id": t["id"]}}}
    if st == "pending":
        why = "deps" if any(repo.get(d)["status"] not in ("verified", "integrated") for d in t["deps"]) else "slot"
        if why == "slot" and t["owned"] and _holders(co, t):
            why = "resources"                                             # otra tarea viva tiene esos recursos: se serializa
        return {**base, "group": "queued", "next_block": {"kind": why, "action": None}}
    # claimed / running: el RUN decide (eventos), no el relato del modelo
    if run is not None:
        if run["status"] in RUN_TERMINAL_BAD:
            return {**base, "group": "failed", "status": run["status"], "note": "el run terminó mal; no es «terminado»"}
        if run["status"] == "interrupted":
            return {**base, "group": "partial", "status": "interrupted", "note": "run interrumpido (EOF sin run.completed)"}
        if run["status"] == "waiting_approval":
            ap = rs.pending_approvals(run["id"])
            if ap:
                a = ap[0]
                return {**base, "group": "waiting", "status": "waiting_approval", "approvals": [{"approval_id": x["approval_id"], "tool": x["tool"]} for x in ap],
                        "next_block": {"kind": "approval", "action": {"type": "open_approval", "run_id": run["id"], "approval_id": a["approval_id"], "tool": a["tool"]}}}
        if run["status"] == "completed":
            return {**base, "group": "working", "note": "el run acabó pero aún no entregó resultado a la tarea"}
    return {**base, "group": "working"}


def build_board(co, pid: str, *, expand: bool = False) -> dict:
    """Tablero de UN proyecto. Nunca mezcla ámbitos: solo tareas de `pid` y solo aprobaciones de SUS runs."""
    tasks = [t for t in co.store.task_list(pid) if t["state"] in ("proposed", "active")]
    cards = [_card(co, t) for t in tasks]
    if expand:
        for c in cards:
            if c["status"] != "proposed":
                c["steps"] = [{"kind": e["kind"], "ts": e["ts"]} for e in co.repo.events(c["id"])][-50:]
    groups = {g: [c for c in cards if c["group"] == g] for g in GROUPS}
    waiting = []
    for c in cards:
        nb = c.get("next_block")
        if c["group"] in ("pending", "waiting", "ready_review", "partial") and nb and nb.get("action"):
            waiting.append({"task_id": c["id"], "title": c["title"], "kind": nb["kind"], "action": nb["action"]})
    for c in cards:                                                   # una aprobación por solicitud pendiente, no solo la primera
        for a in c.get("approvals", [])[1:]:
            waiting.append({"task_id": c["id"], "title": c["title"], "kind": "approval",
                            "action": {"type": "open_approval", "run_id": c["run_id"], "approval_id": a["approval_id"], "tool": a["tool"]}})
    runs = co.run_store.list(pid, 200) if co.run_store is not None else []
    return {"project_id": pid, "enabled": co.is_enabled(pid), "goal": co.store.project(pid)["goal"],
            "counts": {g: len(v) for g, v in groups.items()}, "total": len(cards), "groups": groups, "waiting_for_you": waiting,
            "inbox": co.store.inbox_list(pid, 20), "runs": {"total": len(runs), "by_status": _tally(runs)},
            "generation_slot": {"max_active": co.repo.max_active, "active": sum(1 for c in cards if c["group"] in ("working", "waiting") and c.get("status") in ("claimed", "running", "waiting_approval"))},
            "continuity": _continuity(co),
            "source": "derivado de TaskRepository + RunStore (no del relato del modelo)"}


def _continuity(co) -> dict:
    from app.control_plane.project_coordination import continuity as ct
    return {"suspended": co.store.kv_get("suspended"), "keep_awake": ct.keep_awake_state(co),
            "note": "Con el equipo suspendido o la app cerrada el trabajo se pausa; no continúa en segundo plano."}


def _tally(runs: list[dict]) -> dict:
    out: dict[str, int] = {}
    for r in runs:
        out[r["status"]] = out.get(r["status"], 0) + 1
    return out


def grouped_notification(board: dict) -> dict:
    """Una sola notificación agrupada por proyecto (sin contenido de las tareas): cuántas esperan a la persona y por qué."""
    w = board["waiting_for_you"]
    kinds: dict[str, int] = {}
    for x in w:
        kinds[x["kind"]] = kinds.get(x["kind"], 0) + 1
    return {"project_id": board["project_id"], "waiting": len(w), "by_kind": kinds, "approves_anything": False}
