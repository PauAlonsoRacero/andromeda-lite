"""CC-15 · /api/review: `/code-review`, `/simplify`, `/security-review` con un revisor de solo lectura sin el contexto de la conversación."""
from __future__ import annotations

from fastapi import APIRouter, Body, Request
from fastapi.responses import JSONResponse

from app.harness import review_skills as rs

router = APIRouter(prefix="/api/review", tags=["Review"])


_CLAVES = {"unknown_kind": "err.review_unknown_kind", "model_required": "err.review_model_required"}   # claves literales (las traduce la interfaz)


def _err(key: str, status: int) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": key, "error_key": _CLAVES[key]})


@router.get("/kinds")
async def kinds() -> JSONResponse:
    return JSONResponse({"kinds": list(rs.KINDS), "read_only": True})


@router.post("/{kind}")
async def run_review(kind: str, request: Request, b: dict = Body(default={})) -> JSONResponse:
    return await _run(kind, b, request)


async def _run(kind: str, b: dict, request) -> JSONResponse:
    if kind not in rs.KINDS:
        return _err("unknown_kind", 404)
    from app.agent.ollama_chat import make_chat
    from app.agent.permissions import PermissionEngine
    from app.control_plane.tool_registry import build_registry
    from app.execution.tools import ToolContext
    from app.core.workspace import Workspace, get_workspace_root
    model = str(b.get("model") or "")
    if not model:
        return _err("model_required", 422)
    reg = build_registry()
    ws = Workspace(root=get_workspace_root())
    ctx = ToolContext(workspace=ws, extra={})
    engine = PermissionEngine(reg, ws, mode="plan")                           # solo lectura: el modo plan no deja escribir
    chat = make_chat(request.app.state.settings.ollama_base_url, model, options={"temperature": 0, "num_ctx": 8192})
    res = await rs.review(kind, root=ws.root, registry=reg, chat=chat, ctx=ctx, engine=engine, base=b.get("base") or None)
    return JSONResponse(res, status_code=200 if res.get("status") in ("ok", "no_diff", "unparsed") else 422)


@router.post("/fix/request")
async def fix(b: dict = Body(...)) -> JSONResponse:
    """«Aplicar arreglos»: devuelve la tarea para el agente principal (con aprobación normal y punto de control). No escribe nada."""
    from app.core.workspace import Workspace, get_workspace_root
    from app.execution.tools import ToolContext
    ctx = ToolContext(workspace=Workspace(root=get_workspace_root()), extra={})
    r = rs.fix_request(b.get("findings") if isinstance(b.get("findings"), list) else [], [str(i) for i in (b.get("ids") or [])], ctx)
    return JSONResponse(r, status_code=200 if r.get("ok") else 422)
