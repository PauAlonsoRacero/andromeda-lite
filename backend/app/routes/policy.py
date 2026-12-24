"""Política por proyecto (5.1): leer, guardar y previsualizar «esta regla bloquearía X». Se guarda en el equipo, nunca en el repo."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from app.agent.policy import GROUPS, MAX_RULES, PolicyError, PolicyStore, ProjectPolicy
from app.routes.agent import _data_dir

router = APIRouter()


def _root(folder_id: str | None):
    from app.core.workspace import get_workspace_root
    if not folder_id:
        return get_workspace_root()
    from app.code.folders import FolderError, FolderRegistry
    try:
        return FolderRegistry(_data_dir()).resolve(str(folder_id))
    except FolderError as exc:
        raise HTTPException(400, f"carpeta no válida: {exc}") from exc


def store() -> PolicyStore:
    return PolicyStore(_data_dir() / "policies.json")


@router.get("")
def get_policy(folder_id: str | None = None) -> JSONResponse:
    return JSONResponse({"policy": store().get(_root(folder_id)).to_dict(), "max_rules": MAX_RULES, "groups": sorted(GROUPS) + ["@mcp"]})


@router.put("")
async def put_policy(request: Request, folder_id: str | None = None) -> JSONResponse:
    body = await request.json()
    try:
        pol = store().put(_root(folder_id), body.get("policy") if isinstance(body, dict) else None)
    except PolicyError as exc:
        raise HTTPException(400, str(exc)) from exc
    return JSONResponse({"policy": pol.to_dict(), "rules": pol.count()})


@router.post("/preview")
async def preview(request: Request, folder_id: str | None = None) -> JSONResponse:
    """«Esta regla bloquearía X»: evalúa acciones de ejemplo contra la política PROPUESTA (sin guardarla)."""
    body = await request.json()
    try:
        pol = ProjectPolicy.from_dict((body or {}).get("policy"))
    except PolicyError as exc:
        raise HTTPException(400, str(exc)) from exc
    from app.control_plane.tool_registry import build_registry
    reg = build_registry(run_command=True, web=True, documents=True, memory=True, memory_write=True, patch=True)
    root = _root(folder_id)
    out = []
    for a in (body or {}).get("actions") or []:
        if not isinstance(a, dict) or not isinstance(a.get("tool"), str):
            continue
        t = reg.get(a["tool"])
        out.append(pol.explain(a["tool"], a.get("args") or {}, root, writes=bool(t and not t.read_only) or a["tool"].startswith("mcp__")))
    return JSONResponse({"results": out})
