"""routes/cc_security.py — C1: vistas de SOLO LECTURA de seguridad de ejecución (CC-02 /hooks, CC-30 modo seguro, CC-31 precedencia, CC-33 notas).

Ninguna ruta modifica nada ni concede permisos. Prefijo /api/cc (compartido con otras fichas; rutas distintas)."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse

router = APIRouter(prefix="/api/cc", tags=["CC-Security"])


def _data_dir():
    from app.platform_support import paths
    return paths.data_dir()


@router.get("/hooks")
async def hooks_overview() -> JSONResponse:
    """CC-02: `/hooks` de solo lectura: mapa de eventos frente a Claude Code, hooks internos registrados y ganchos de usuario cargados."""
    from app.agent.hooks import HookStore
    from app.core import hook_events
    hs = HookStore(_data_dir() / "hooks.json")
    hooks = hs.load()
    return JSONResponse(hook_events.overview(hooks, hs.error, hs.endpoints))


@router.get("/safe-mode")
async def safe_mode_state() -> JSONResponse:
    """CC-30: estado del modo seguro (banner y categorías desactivadas). Solo se cambia al arrancar con la bandera."""
    from app.core import safe_mode
    return JSONResponse({"active": safe_mode.active(), "banner": safe_mode.banner(), "read_only": True})


@router.get("/config-precedence")
async def config_precedence(folder_id: str = "") -> JSONResponse:
    """CC-31: matriz clave × ámbito y «qué valor rige y por qué». Con `folder_id` incluye lo hallado (e ignorado) en ese repositorio."""
    from app.core import config_precedence as cp
    root = None
    if folder_id:
        from app.routes.code import _root
        root = _root(folder_id)
    try:
        return JSONResponse(cp.explain(root))
    except Exception as exc:                                   # noqa: BLE001
        raise HTTPException(500, f"no se pudo calcular la precedencia: {type(exc).__name__}") from exc


@router.get("/permission-notes")
async def permission_notes() -> JSONResponse:
    """CC-33: sintaxis de reglas por parámetro y la limitación honesta de las reglas de comando."""
    from app.agent.permissions import COMMAND_RULE_LIMIT
    return JSONResponse({"syntax": ["block:herramienta", "block:herramienta(ruta/**)", "block:herramienta(@parametro=glob)", "ask:… · allow:…"],
                         "order": "block → ask → allow; un block no se salta por especificidad ni por escribir la ruta de otra forma",
                         "bare_block": "un block de nombre desnudo retira la herramienta del contexto del modelo",
                         "command_rule_limit": COMMAND_RULE_LIMIT})
