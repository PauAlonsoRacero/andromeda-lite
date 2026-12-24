"""Tareas programadas (1.3): CRUD + «ejecutar ahora». La lógica vive en app/core/schedules.py."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.responses import JSONResponse

from app.control_plane.schedule_store import Scheduler, ScheduleError, ScheduleStore
from app.routes.improve import _pick_model

from app.control_plane.schedules import _check_project as _check_project, build_runner as build_runner, init_schedules as init_schedules


router = APIRouter(prefix="/api/schedules", tags=["Schedules"])

def _store(request: Request) -> ScheduleStore:
    s = getattr(request.app.state, "schedule_store", None)
    if s is None:
        raise HTTPException(503, "las tareas programadas no están disponibles")
    return s


@router.get("")
async def listar(request: Request) -> JSONResponse:
    sch = getattr(request.app.state, "scheduler", None)
    from app.control_plane.schedule_store import public_state
    _now = datetime.now()
    _ts = [{**t, "state": public_state(t, _now)} for t in _store(request).list()]            # CC-12: estado visible y límites declarados
    return JSONResponse({"tasks": _ts, "running": sch.running if sch else None})


@router.get("/limits")
async def limites() -> JSONResponse:
    """CC-12: tope, intervalo mínimo, políticas de lo perdido y caducidad que declara esta implementación."""
    from app.control_plane.schedule_store import limits
    return JSONResponse(limits())


@router.post("")
async def crear(request: Request, body: dict = Body(...)) -> JSONResponse:
    try:
        from app.control_plane.schedule_store import validate
        if "project_id" in body:
            _check_project(request.app, validate(body))
        return JSONResponse(_store(request).create(body, datetime.now()), status_code=201)
    except ScheduleError as exc:
        raise HTTPException(400, str(exc)) from exc


# ── NEW-44: informe diario (declarado ANTES de /{sid} para que «daily-report» no se tome por un id) ──
def _dr_error(exc) -> JSONResponse:
    code = 404 if exc.key == "err.daily_not_found" else 400
    return JSONResponse(status_code=code, content={"error": "daily_report", "error_key": exc.key})


@router.get("/daily-report")
async def daily_get() -> JSONResponse:
    """NEW-44: configuración (fuentes autorizadas, hora, modo, presupuesto) e informes recientes."""
    from app.control_plane import daily_report as dr
    return JSONResponse({"config": dr.load_config(), "reports": dr.list_reports()})


@router.put("/daily-report")
async def daily_put(body: dict = Body(...)) -> JSONResponse:
    """NEW-44: guarda la configuración. Solo desde aquí (Ajustes): ningún contenido externo la cambia."""
    from app.control_plane import daily_report as dr
    try:
        return JSONResponse({"config": dr.save_config(body)})
    except dr.ReportError as exc:
        return _dr_error(exc)


@router.post("/daily-report/run")
async def daily_run(request: Request) -> JSONResponse:
    """NEW-44: genera el informe de hoy ahora (las fuentes RSS solo salen a la red con consentimiento y por netpolicy)."""
    from app.control_plane import daily_report as dr
    cfg = dr.load_config()
    if not cfg["sources"]:
        return JSONResponse(status_code=400, content={"error": "daily_report", "error_key": "err.daily_no_sources"})
    return JSONResponse(await dr.generate(cfg, summarize=dr.make_summarizer(request.app)))


@router.get("/daily-report/{date}")
async def daily_one(date: str) -> JSONResponse:
    from app.control_plane import daily_report as dr
    r = dr.get_report(date)
    if r is None:
        return JSONResponse(status_code=404, content={"error": "daily_report", "error_key": "err.daily_not_found"})
    return JSONResponse(r)


@router.post("/daily-report/{date}/publish")
async def daily_publish(date: str) -> JSONResponse:
    """NEW-44: modo propuesta → el usuario decide publicarlo como artefacto de documento."""
    from app.control_plane import daily_report as dr
    try:
        return JSONResponse(dr.publish(date))
    except dr.ReportError as exc:
        return _dr_error(exc)


@router.patch("/{sid}")
async def editar(sid: str, request: Request, body: dict = Body(...)) -> JSONResponse:
    try:
        t = _store(request).update(sid, body, datetime.now())
    except ScheduleError as exc:
        raise HTTPException(400, str(exc)) from exc
    if not t:
        raise HTTPException(404, "no existe esa tarea")
    return JSONResponse(t)


@router.post("/{sid}/grant")
async def conceder(sid: str, request: Request, body: dict = Body(...)) -> JSONResponse:
    """Concede escritura por tiempo limitado (minutos). Sin ella, una tarea con tools=act solo lee."""
    try:
        from app.security import permissions
        task = _store(request).get(sid)
        if task and task.get("project_id"):
            permissions.audit().record("user", "schedule_grant_request",
                                       {"id": sid, "project_id": task["project_id"], "minutes": body.get("minutes")},
                                       0.0, True, 0, decision="solicitud")
        t = _store(request).grant(sid, body.get("minutes"), datetime.now())
    except ScheduleError as exc:
        raise HTTPException(400, str(exc)) from exc
    if not t:
        raise HTTPException(404, "no existe esa tarea")
    return JSONResponse(t)


@router.delete("/{sid}/grant")
async def revocar(sid: str, request: Request) -> JSONResponse:
    t = _store(request).revoke(sid)
    if not t:
        raise HTTPException(404, "no existe esa tarea")
    return JSONResponse(t)


@router.delete("/{sid}")
async def borrar(sid: str, request: Request) -> JSONResponse:
    if not _store(request).delete(sid):
        raise HTTPException(404, "no existe esa tarea")
    return JSONResponse({"deleted": sid})


@router.post("/{sid}/run")
async def ejecutar_ahora(sid: str, request: Request) -> JSONResponse:
    store, sch = _store(request), getattr(request.app.state, "scheduler", None)
    task = store.get(sid)
    if not task or sch is None:
        raise HTTPException(404, "no existe esa tarea")
    if sch.running:
        raise HTTPException(409, "ya hay una tarea ejecutándose")
    if not _pick_model(request, task.get("model")):
        raise HTTPException(409, "no hay ningún modelo instalado")
    return JSONResponse(await sch.run_task(task))
