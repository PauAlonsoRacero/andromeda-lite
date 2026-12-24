"""routes/rooms.py — NEW-39: salas de agentes temporales (sobre TeamRun/subagentes existentes, ver agent/mas_rooms.py).

GET  /api/rooms/templates        plantillas y perfiles de subagente disponibles
GET  /api/rooms                  salas (vivas y trazas de las terminadas)
POST /api/rooms                  crear desde plantilla o petición {goal, template?|roles[], budget?, model, wait?}
GET  /api/rooms/{rid}            estado, traza, resultados y tareas
POST /api/rooms/{rid}/cancel     cancela la sala y, en cascada, sus tareas, mensajes y reclamos
POST /api/rooms/{rid}/review     decisión humana {approved, note}: único camino para cerrar con resultados integrados
"""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.control_plane import agent_rooms as mr

router = APIRouter()
_LIVE: dict[str, mr.Room] = {}


def _err(code: str, status: int) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": code, "error_key": "err." + code})


def _profiles() -> dict:
    from app.harness import subagents as sa
    return {k: v for k, v in sa.load().items() if not getattr(v, "writes", False)}     # Lite: sin perfiles que escriben


def _runner(request: Request, room: mr.Room, model: str):
    """Ejecutor de un rol: subagente real con el presupuesto y el candado del equipo (solo lectura). None sin modelo."""
    if not model:
        return None
    from app.agent.ollama_chat import make_chat
    from app.control_plane.tool_registry import build_registry
    from app.execution.tools import ToolContext
    from app.core.workspace import Workspace, get_workspace_root
    chat = make_chat(request.app.state.settings.ollama_base_url, model, options={"temperature": 0, "num_ctx": 4096}, timeout=180.0)
    return room.team.child_runner(registry=build_registry(), chat=chat, ctx=ToolContext(Workspace(get_workspace_root())),
                                  specs=_profiles())


async def _first_local_model(request: Request) -> str:
    """Modo automático (como el chat): el primer modelo instalado en el Ollama local configurado; sin él, se pide uno."""
    try:
        from app.providers.inference_backend import OllamaBackend
        ms = await OllamaBackend(request.app.state.settings.ollama_base_url).list_models()
        return str(ms[0]) if ms else ""
    except Exception:                                    # noqa: BLE001 — sin Ollama: no hay modelo
        return ""


def _view(room_id: str) -> dict | None:
    r = _LIVE.get(room_id)
    if r is not None:
        return {**r.state, "tasks": r.tasks()}
    s = mr.load_trace(room_id)
    if s is not None:
        s["tasks"] = s.get("final_tasks", [])
    return s


@router.get("/templates")
async def templates() -> JSONResponse:
    return JSONResponse({"templates": mr.TEMPLATES, "profiles": sorted(_profiles()), "close": list(mr.CLOSE_CRITERIA)})


@router.get("")
async def list_rooms() -> JSONResponse:
    return JSONResponse({"rooms": mr.list_traces()})


@router.post("")
async def create_room(request: Request) -> JSONResponse:
    try:
        body = await request.json()
    except Exception:                                    # noqa: BLE001
        body = None
    if not isinstance(body, dict):
        return _err("room_bad_request", 400)
    try:
        spec = mr.build_spec(body, set(_profiles()))
    except mr.RoomError as exc:
        return _err(exc.key, 400)
    model = str(body.get("model") or "") or await _first_local_model(request)
    if not model:
        return _err("room_model_required", 409)
    room = mr.Room(spec)
    runner = _runner(request, room, model)
    if runner is None:
        room.cancel(reason="no_model")
        return _err("room_model_required", 409)
    _LIVE[room.id] = room

    async def go():
        try:
            await room.work(runner)
        finally:
            if room.state["status"] in mr.TERMINAL:
                _LIVE.pop(room.id, None)
    if body.get("wait"):
        await go()
    else:
        room.task = asyncio.get_running_loop().create_task(go())
    return JSONResponse({"room": _view(room.id) or room.state})


@router.get("/{rid}")
async def get_room(rid: str) -> JSONResponse:
    v = _view(rid)
    return JSONResponse({"room": v}) if v else _err("room_not_found", 404)


@router.post("/{rid}/cancel")
async def cancel_room(rid: str) -> JSONResponse:
    r = _LIVE.pop(rid, None)
    if r is None:
        v = _view(rid)
        return _err("room_finished", 409) if v else _err("room_not_found", 404)
    r.cancel(reason="user")
    return JSONResponse({"room": _view(rid)})


@router.post("/{rid}/review")
async def review_room(rid: str, request: Request) -> JSONResponse:
    r = _LIVE.get(rid)
    if r is None:
        return _err("room_not_in_review", 409) if _view(rid) else _err("room_not_found", 404)
    try:
        body = await request.json()
    except Exception:                                    # noqa: BLE001
        body = {}
    if not isinstance(body, dict) or not isinstance(body.get("approved"), bool):
        return _err("room_bad_request", 400)
    try:
        r.review(approved=body["approved"], reviewer="human", note=str(body.get("note") or ""))
    except mr.RoomError as exc:
        return _err(exc.key, 409)
    _LIVE.pop(rid, None)
    return JSONResponse({"room": _view(rid)})
