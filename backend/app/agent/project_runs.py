"""project_runs.py — resumen de ejecuciones de los chats de un proyecto (maestro 1.2 §11.6, solo lectura).

REGLA: el panel Progreso de un chat se alimenta SOLO de los eventos de ese `session_id`. Este módulo existe para la vista «Proyecto»,
que muestra UNA FILA por chat (estado, paso actual, n/m, salidas) calculada de los eventos de CADA chat por separado: nunca mezcla pasos.

· Un chat incógnito no aparece nunca (ni siquiera por su id).
· La vista solo existe con ≥ 2 chats del proyecto (decisión cerrada por Pau): con menos devuelve `available=false`.
· Estados: idle | queued | running | needs_approval | done | error. «queued» llega de quien conoce la cola (hoy no hay cola real en
  el gestor de trabajos: se acepta por parámetro y los tests lo cubren; NO VERIFICADO con varios modelos en una sola GPU).
· Grupos y orden: needs_approval · running · queued · done/error · idle.
"""
from __future__ import annotations

from app.eventlog.store import replay

MIN_CHATS = 2
GROUP_ORDER = {"needs_approval": 0, "running": 1, "queued": 2, "error": 3, "done": 4, "idle": 5}
_STATE_TO_STATUS = {"started": "running", "done": "done", "stopped": "done", "cancelled": "idle", "error": "error",
                    "context_overflow": "error", "discarded": "idle", "resumed": "running"}


def summarize(events: list[dict], *, live: str | None = None, queued: bool = False) -> dict:
    """Resumen de UNA sesión a partir de SUS eventos. `live` = estado del trabajo en memoria («running»/«waiting_approval»)."""
    st = replay(events)
    status = _STATE_TO_STATUS.get(st.get("state") or "", "idle")
    if live == "waiting_approval":
        status = "needs_approval"
    elif live == "running":
        status = "running"
    elif queued and status in ("idle", "done"):
        status = "queued"
    todo = st.get("todo") or []
    total = len(todo)
    done = sum(1 for i in todo if (i or {}).get("status") == "done")
    cur = next(((n, i) for n, i in enumerate(todo, 1) if (i or {}).get("status") == "in_progress"), None)
    return {"status": status, "step_idx": cur[0] if cur else done, "step_total": total, "steps_done": done,
            "current_step_title": ((cur[1] or {}).get("title") or (cur[1] or {}).get("text") or "") if cur else "",
            "updated_at": events[-1]["ts"] if events else None, "outputs_count": len(st.get("outputs") or []),
            "seq": events[-1]["seq"] if events else 0}


def project_runs(project_id: str, convs: list[dict], events_for, live_for=lambda cid: None, queued_for=lambda cid: False) -> dict:
    """`convs`: conversaciones (dict con id, title, project_id, extra/incognito opcional). `events_for(cid)` → eventos de ESA sesión."""
    mine = [c for c in convs if c.get("project_id") == project_id and not c.get("incognito")]
    if len(mine) < MIN_CHATS:
        return {"available": False, "min_chats": MIN_CHATS, "runs": [], "note": "La vista Proyecto aparece con 2 o más chats del proyecto."}
    runs = []
    for c in mine:
        cid = c["id"]
        r = summarize(events_for(cid), live=live_for(cid), queued=bool(queued_for(cid)))
        r.update({"conversation_id": cid, "title": c.get("title") or ""})
        runs.append(r)
    runs.sort(key=lambda r: (GROUP_ORDER.get(r["status"], 9), -(r["updated_at"] or 0)))
    return {"available": True, "min_chats": MIN_CHATS, "runs": runs,
            "totals": {"steps_done": sum(r["steps_done"] for r in runs), "steps_total": sum(r["step_total"] for r in runs),
                       "outputs": sum(r["outputs_count"] for r in runs), "needs_approval": sum(r["status"] == "needs_approval" for r in runs)},
            "note": "El panel Progreso del chat solo muestra ese chat."}
