"""CC-13 · /api/goal: meta de la sesión (condición + tope obligatorio de turnos/tiempo). La lógica vive en app/agent/goal.py."""
from __future__ import annotations

from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.responses import JSONResponse

from app.agent.goal import GoalError, GoalStore
from app.platform_support import paths as _paths

router = APIRouter(prefix="/api/goal", tags=["Goal"])


def goal_store(request_or_app) -> GoalStore:
    app = getattr(request_or_app, "app", request_or_app)
    st = app.state
    if not hasattr(st, "goal_store"):
        st.goal_store = GoalStore(_paths.data_dir() / "goals.json")
    return st.goal_store


@router.get("")
async def get_goal(request: Request, conv_id: str = "agent") -> JSONResponse:
    g = goal_store(request).get(conv_id)
    return JSONResponse({"goal": g.public() if g else None})


@router.put("")
async def set_goal(request: Request, body: dict = Body(...)) -> JSONResponse:
    try:
        g = goal_store(request).set(str(body.get("conv_id") or "agent")[:128], str(body.get("condition") or ""),
                                    max_turns=int(body.get("max_turns") or 0), max_seconds=float(body.get("max_seconds") or 0),
                                    max_tokens=int(body.get("max_tokens") or 0))
    except (GoalError, ValueError, TypeError) as exc:
        raise HTTPException(422, str(exc)) from exc
    return JSONResponse({"goal": g.public()})


@router.delete("")
async def clear_goal(request: Request, conv_id: str = "agent") -> JSONResponse:
    g = goal_store(request).clear(conv_id)
    return JSONResponse({"goal": g.public() if g else None})
