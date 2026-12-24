"""commands.py — Slash commands disponibles para el chat y para Code."""
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.core.slash_commands import catalog, list_commands

router = APIRouter()


@router.get("")
async def commands() -> JSONResponse:
    return JSONResponse(content={"commands": list_commands()})


@router.get("/catalog")
async def commands_catalog(request: Request) -> JSONResponse:
    """CODE-02: integrados + skills invocables + prompts MCP (ya listados; sin red). Solo lectura: listar no concede nada."""
    mgr = getattr(request.app.state, "mcp_manager", None)
    try:
        prompts = mgr.prompts_catalog() if mgr is not None else []
    except Exception:                                      # noqa: BLE001 — un MCP roto no esconde los comandos integrados
        prompts = []
    return JSONResponse(content=catalog(getattr(request.app.state, "skill_registry", None), prompts))
