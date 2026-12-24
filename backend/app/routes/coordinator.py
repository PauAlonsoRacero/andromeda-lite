"""/api/coordinator — PMN-011..015: coordinador de proyecto opt-in (bandeja, tablero, snapshots, integración, continuidad).

Solo adapta HTTP a `core.coordinator`. Las decisiones humanas (aceptar propuesta/resultado, integrar, actualizar contexto, reconciliar,
mantener despierto) llegan por esta API de interfaz (`via="ui"`); ninguna ruta aprueba acciones de herramientas de un worker: eso sigue
siendo `/api/agent` (aprobaciones) y `RunStore`. Un mensaje a `/message` es un dato.
"""
from __future__ import annotations

import os
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.control_plane.project_coordination import board as _board
from app.control_plane.project_coordination import continuity as _ct
from app.control_plane.project_coordination import integration as _it
from app.control_plane.project_coordination import snapshots as _sn
from app.control_plane.project_coordination.coordinator import Coordinator, CoordinatorError, CoordinatorOff, NotHuman

from app.control_plane.coordinator import get_coordinator as get_coordinator

router = APIRouter(prefix="/api/coordinator", tags=["Coordinator"])
H = {"approved_by": "human", "via": "ui"}


def _co(request: Request) -> Coordinator:
    return get_coordinator(request.app)


def _err(exc: Exception) -> JSONResponse:
    code, key = 400, "err.invalid_request"
    if isinstance(exc, CoordinatorOff):
        code, key = 409, "err.coordinator_off"
    elif isinstance(exc, NotHuman):
        code, key = 403, "err.forbidden"
    return JSONResponse(status_code=code, content={"error_key": key, "message": str(exc)[:300]})


async def _body(request: Request) -> dict:
    try:
        b = await request.json()
    except Exception:                                                              # noqa: BLE001
        return {}
    return b if isinstance(b, dict) else {}


def _root(co: Coordinator, task_id: str) -> Path:
    from app.memory import projects as pj
    t = co.store.task_get(task_id)
    if t is None:
        raise CoordinatorError("tarea desconocida")
    return pj.project_root(t["project_id"])


@router.get("/{pid}/board")
async def board(request: Request, pid: str, expand: bool = False) -> JSONResponse:
    return JSONResponse(_board.build_board(_co(request), pid, expand=expand))


@router.post("/{pid}/enable")
async def enable(request: Request, pid: str) -> JSONResponse:
    b = await _body(request)
    return JSONResponse(_co(request).enable(pid, bool(b.get("enabled", True)), b.get("goal")))


@router.post("/{pid}/message")
async def message(request: Request, pid: str) -> JSONResponse:
    try:
        return JSONResponse(_co(request).submit(pid, str((await _body(request)).get("text") or "")))
    except CoordinatorError as exc:
        return _err(exc)


@router.post("/{pid}/dispatch")
async def dispatch(request: Request, pid: str) -> JSONResponse:
    c = _co(request).dispatch(pid)
    return JSONResponse({"claim": None if c is None else {"task_id": c.task_id, "owner": c.owner, "fence": c.fence}})


@router.post("/tasks/{task_id}/{action}")
async def task_action(request: Request, task_id: str, action: str) -> JSONResponse:
    co, b = _co(request), await _body(request)
    try:
        if action == "accept-proposal":
            return JSONResponse(co.accept_proposal(task_id, deps=b.get("deps"), owned=b.get("owned"), acceptance=b.get("acceptance"), **H))
        if action == "reject-proposal":
            return JSONResponse(co.reject_proposal(task_id, **H))
        if action == "accept-result":
            return JSONResponse(co.accept_result(task_id, **H))
        if action == "verify":
            return JSONResponse({"status": co.verify_result(task_id, bool(b.get("ok")), "human-ui")})
        if action == "integrate":
            return JSONResponse({"integrated": co.integrate(task_id)})
        if action == "bind-job":
            co.bind_job(task_id, str(b.get("job_id") or ""))
            return JSONResponse({"ok": True})
        if action == "context":
            return JSONResponse(_sn.context_delta(co, task_id))
        if action == "context-update":
            return JSONResponse(_sn.apply_update(co, task_id, at_boundary=bool(b.get("at_boundary")), **H))
        if action == "summary":
            return JSONResponse(_sn.return_summary(co, task_id))
        if action == "reconcile":
            return JSONResponse({"status": _ct.reconcile_task(co, task_id, str(b.get("outcome") or ""), result_ref=b.get("result_ref"), **H)})
        if action == "changes":
            return JSONResponse(_it.propose_change(co, task_id, str(b.get("rel") or ""), str(b.get("new_text") or ""), root=_root(co, task_id)))
        if action == "keep-awake":
            return JSONResponse(_ct.request_keep_awake(co, task_id, **H))
    except Exception as exc:                                                        # noqa: BLE001 — se traduce a un error tipado
        if isinstance(exc, (CoordinatorError, KeyError)) or exc.__class__.__name__ in ("TaskError", "LeaseError", "ProjectError", "WorkspaceError"):
            return _err(exc)
        raise
    return JSONResponse(status_code=404, content={"error_key": "err.not_found"})


@router.get("/tasks/{task_id}/context")
async def context(request: Request, task_id: str) -> JSONResponse:
    try:
        return JSONResponse(_sn.context_delta(_co(request), task_id))
    except Exception as exc:                                                        # noqa: BLE001
        return _err(exc)


@router.get("/tasks/{task_id}/changes")
async def changes(request: Request, task_id: str) -> JSONResponse:
    co = _co(request)
    try:
        root = _root(co, task_id)
    except CoordinatorError as exc:
        return _err(exc)
    return JSONResponse({"changes": [_it.get_proposal(co, p["id"], root=root) for p in _it.list_proposals(co, task_id)]})


@router.post("/changes/{change_id}/{action}")
async def change_action(request: Request, change_id: str, action: str) -> JSONResponse:
    co, b = _co(request), await _body(request)
    try:
        t = co.store.task_get(_it.get_proposal(co, change_id)["task_id"])
        from app.memory import projects as pj
        root = pj.project_root(t["project_id"])
        if action == "apply":
            return JSONResponse(_it.apply_proposal(co, change_id, root=root, confirm_outside_scope=bool(b.get("confirm_outside_scope")), **H))
        if action == "rebase":
            return JSONResponse(_it.rebase(co, change_id, root=root))
        if action == "undo":
            return JSONResponse(_it.undo_proposal(co, change_id, root=root, **H))
        if action == "reject":
            return JSONResponse(_it.reject_proposal(co, change_id, **H))
    except (CoordinatorError, KeyError) as exc:
        return _err(exc)
    return JSONResponse(status_code=404, content={"error_key": "err.not_found"})


@router.post("/suspend")
async def suspend(request: Request) -> JSONResponse:
    return JSONResponse(_ct.suspend(_co(request), "user"))


@router.post("/resume")
async def resume(request: Request) -> JSONResponse:
    return JSONResponse(_ct.resume(_co(request)))
