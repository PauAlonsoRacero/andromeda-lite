"""/api/runs — ejecuciones persistidas (P59): lista por proyecto, detalle con eventos y cancelación."""
from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

router = APIRouter(prefix="/api/runs", tags=["Runs"])


def _store(request: Request):
    return getattr(request.app.state, "run_store", None)


@router.get("")
async def list_runs(request: Request, project_id: str | None = None, limit: int = 50) -> JSONResponse:
    s = _store(request)
    if s is None:
        return JSONResponse({"runs": []})
    return JSONResponse({"runs": s.list(project_id, min(max(limit, 1), 200))})


_ACTIVOS = ("running", "waiting_approval", "pending")


@router.get("/active-summary")
async def active_summary(request: Request) -> JSONResponse:
    """PMN-020: cuánto trabajo vivo hay (el cierre de ventana decide con esto). Solo cuenta; no cambia nada."""
    s = _store(request)
    import sys
    from app.desktop import lifecycle
    jobs = sum(1 for r in s.list(None, 200) if r.get("status") in _ACTIVOS) if s is not None else 0
    appr = len(s.pending_approvals()) if s is not None else 0
    d = lifecycle.decide("window_close", platform=sys.platform, active_jobs=jobs, approvals_pending=appr)
    return JSONResponse({"jobs": jobs, "approvals_pending": appr, "action": d.action, "choices": list(d.choices)})


@router.post("/shutdown")
async def shutdown(request: Request) -> JSONResponse:
    """PMN-020: ejecuta la elección de cierre. `checkpoint_and_quit`: el estado queda en `interrupted` (lo fija `recover_after_restart`
    al volver); `cancel_and_quit`: pide cancelar cada run activo. NUNCA decide ni concede aprobaciones. Solo desde la propia máquina."""
    from app.desktop import lifecycle
    try:
        body = await request.json()
    except Exception:                                            # noqa: BLE001
        body = {}
    choice = str((body or {}).get("choice") or "")
    out = lifecycle.apply_choice(choice)
    s = _store(request)
    n = 0
    if s is not None and out.job_state == "cancelled":
        for r in s.list(None, 200):
            if r.get("status") in _ACTIVOS and s.request_cancel(r["id"]):
                n += 1
    return JSONResponse({"steps": list(out.steps), "job_state": out.job_state, "cancel_requested": n, "approvals_changed": False})


@router.get("/{run_id}")
async def get_run(request: Request, run_id: str, project_id: str | None = None, after: int = 0) -> JSONResponse:
    s = _store(request)
    r = s.get(run_id, project_id) if s else None
    if r is None:
        return JSONResponse(status_code=404, content={"error_key": "err.not_found"})
    if r.get("cancel_requested") and r.get("status") in ("running", "waiting_approval", "pending"):
        r = {**r, "state": "cancelling"}
    return JSONResponse({"run": r, "events": s.events(run_id, after), "checkpoint": s.last_checkpoint(run_id)})


@router.get("/{run_id}/inspector")
async def run_inspector(request: Request, run_id: str, project_id: str | None = None) -> JSONResponse:
    """P70: autoridad efectiva AHORA + historial de inspecciones del run. Solo lectura: no concede ni aprueba nada."""
    from app.control_plane import run_inspector as inspector
    s = _store(request)
    r = s.get(run_id, project_id) if s else None
    if r is None:
        return JSONResponse(status_code=404, content={"error_key": "err.not_found"})
    hist = s.inspections(run_id)
    actual = inspector.current(run_id=run_id)
    return JSONResponse({"current": actual, "history": hist, "changes": inspector.diff(hist[-1] if hist else None, actual)})


@router.get("/{run_id}/trace")
async def run_trace(request: Request, run_id: str, project_id: str | None = None) -> JSONResponse:
    """AND-29: trazado completo (ciclo de vida, eventos, inspecciones, pasos medidos, uso/coste). Solo lectura, sanitizado."""
    from app.platform_support.paths import data_dir
    from app.control_plane import run_inspector as inspector
    from app.metrics.agent_spans import AgentSpanStore
    s = _store(request)
    if s is None or s.get(run_id, project_id) is None:
        return JSONResponse(status_code=404, content={"error_key": "err.not_found"})
    t = inspector.full_trace(run_id, run_store=s, span_store=AgentSpanStore(data_dir() / "agent_spans.db"))
    if t is None:
        return JSONResponse(status_code=404, content={"error_key": "err.not_found"})
    return JSONResponse(t)


def _jm(request: Request):
    return getattr(request.app.state, "agent_jobs", None)


def _visible(request: Request, run_id: str, project_id: str | None) -> bool:
    """AME-027: el run existe y pertenece al proyecto indicado. Ajeno e inexistente son indistinguibles (404 para ambos).
    Un run sin fila en el RunStore (incógnito) solo es visible si hay un trabajo vivo con ese id."""
    s = _store(request)
    if s is not None and s.get(run_id, project_id) is not None:
        return True
    if s is not None and s.get(run_id) is not None:
        return False                                      # existe pero en otro proyecto
    jm = _jm(request)
    return project_id is None and jm is not None and jm.get(run_id) is not None


@router.post("/{run_id}/cancel")
async def cancel_run(request: Request, run_id: str, project_id: str | None = None) -> JSONResponse:
    """AME-027: pide la cancelación al ejecutor vivo (JobManager.cancel). El estado es `cancelling` hasta que el trabajo termina y
    `finish_run` lo cierra como `cancelled`; solo si NO hay ejecutor vivo (p. ej. reinicio) nadie puede confirmarlo y se cierra ya."""
    if not _visible(request, run_id, project_id):
        return JSONResponse(status_code=404, content={"error_key": "err.not_found"})
    s = _store(request)
    jm = _jm(request)
    requested = bool(s and s.request_cancel(run_id))
    live = bool(jm is not None and jm.get(run_id) is not None and jm.cancel(run_id))
    if live:
        return JSONResponse({"requested": True, "state": "cancelling", "live": True})
    if s is not None and s.get(run_id) is not None and s.cancel_run(run_id, "user_cancel"):
        return JSONResponse({"requested": True, "state": "cancelled", "live": False})
    return JSONResponse({"requested": requested, "state": "cancelling" if requested else "noop", "live": False})


# ── P76: redirección y cola de mensajes ─────────────────────────────────────────────────────────
@router.post("/{run_id}/messages")
async def post_message(request: Request, run_id: str) -> JSONResponse:
    from app.core.runs.mailbox import MailboxError
    from app.core.runs.mailbox_registry import mailbox_for
    if not _visible(request, run_id, request.query_params.get("project_id")):
        return JSONResponse(status_code=404, content={"error_key": "err.not_found"})
    b = await request.json()
    mb = mailbox_for(run_id)
    if mb is None:
        return JSONResponse(status_code=404, content={"error_key": "err.not_found"})
    try:
        m = mb.post(str(b.get("kind") or ""), str(b.get("text") or ""), run_id=b.get("run_id"), msg_id=b.get("id"))
    except MailboxError as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})
    return JSONResponse({"message": m, "pending": mb.pending()})


@router.get("/{run_id}/messages")
async def list_messages(request: Request, run_id: str, project_id: str | None = None) -> JSONResponse:
    from app.core.runs.mailbox_registry import mailbox_for
    mb = mailbox_for(run_id) if _visible(request, run_id, project_id) else None
    if mb is None:
        return JSONResponse(status_code=404, content={"error_key": "err.not_found"})
    return JSONResponse({"pending": mb.pending(), "applied": mb.confirmation(), "revision": mb.revision, "paused": mb.paused})


@router.delete("/{run_id}/messages/{msg_id}")
async def delete_message(request: Request, run_id: str, msg_id: str, project_id: str | None = None) -> JSONResponse:
    from app.core.runs.mailbox_registry import mailbox_for
    if not _visible(request, run_id, project_id):
        return JSONResponse(status_code=404, content={"error_key": "err.not_found"})
    mb = mailbox_for(run_id)
    return JSONResponse({"removed": bool(mb and mb.remove(msg_id))})
