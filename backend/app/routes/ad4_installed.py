"""routes/ad4_installed.py — AD4 IN-05/IN-07: rutas de SOLO LECTURA.

GET  /api/installed                      lo instalado con tokens siempre activos, tokens bajo demanda, último uso y acciones
GET  /api/installed/{id}/verify          mide el prompt inicial real con y sin ese plugin y lo compara con lo mostrado
GET  /api/installed/{id}/uninstall-plan  plan de desinstalación (install_tx.uninstall dry_run=True); nada se desinstala aquí
POST /api/import-preview                 {path | zip_id}: fase 1 del importador (qué se importa, descarta y queda pendiente de aprobación)
Desactivar/activar usa la ruta existente `POST /api/plugins/{id}`; aprobar lo pendiente de una importación lo hace la persona por la UI
(install_tx.approve), nunca estas rutas. CABLEADO PENDIENTE: `app.include_router(ad4_installed.router)` en `app/__init__.py`."""
from __future__ import annotations

import asyncio
import re

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from app.importers import preview as ip
from app.installation import cost as ic
from app.routes.plugins import data_dir, plugins_dir

router = APIRouter(tags=["installed"])
_ID = re.compile(r"^[A-Za-z0-9._:-]{1,120}$")


def _tx():
    try:
        from app.installation import transactions as install_tx
        return install_tx
    except ImportError:
        return None


def _usage(request: Request):
    try:
        from app.skills.usage import UsageStore
        return dict(UsageStore(data_dir(request)).view()["skills"])
    except Exception:                                                # noqa: BLE001 — sin datos de uso no se afirma «sin uso»
        return None


@router.get("/api/installed")
async def installed(request: Request) -> JSONResponse:
    mgr = getattr(request.app.state, "mcp_manager", None)
    tools = [{"server": getattr(t, "server_id", "?"), "name": t.name, "description": t.description, "schema": t.input_schema}
             for t in (getattr(mgr, "tools", None) or [])] if mgr is not None else None
    rep = await asyncio.to_thread(ic.measure, plugins_dir(request), data_dir(request), usage=_usage(request), mcp_tools=tools,
                                  tx_available=_tx() is not None)
    return JSONResponse(rep)


@router.get("/api/installed/{plugin_id}/verify")
async def verify(plugin_id: str, request: Request) -> JSONResponse:
    if not _ID.match(plugin_id):
        raise HTTPException(400, "identificador no válido")
    return JSONResponse(await asyncio.to_thread(ic.verify_reduction, plugins_dir(request), data_dir(request), plugin_id))


@router.get("/api/installed/{plugin_id}/uninstall-plan")
async def uninstall_plan(plugin_id: str, request: Request, keep_data: bool = False, project: str | None = None) -> JSONResponse:
    if not _ID.match(plugin_id):
        raise HTTPException(400, "identificador no válido")
    return JSONResponse(ic.uninstall_plan(plugin_id, project=project, keep_data=keep_data))


@router.post("/api/import-preview")
async def import_preview(request: Request) -> JSONResponse:
    from app.routes.imports import _origin
    try:
        body = await request.json()
    except ValueError as exc:
        raise HTTPException(400, "el cuerpo debe ser JSON") from exc
    origin = _origin(request, body if isinstance(body, dict) else {})
    try:
        return JSONResponse(await asyncio.to_thread(ip.preview, origin))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
