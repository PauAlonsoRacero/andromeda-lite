"""/api/incidents — «Reportar un comportamiento extraño» (P52). Solo si el usuario activó el registro (opt-in)."""
from __future__ import annotations

from app.platform_support import paths as _paths
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, PlainTextResponse

router = APIRouter(prefix="/api/incidents", tags=["Incidents"])


def _store(request: Request):
    from pathlib import Path

    from app.core.incidents import IncidentStore
    s = getattr(request.app.state, "incident_store", None)
    if s is None:
        import os
        d = _paths.data_dir()
        s = request.app.state.incident_store = IncidentStore(d / "incidents.db")
    return s


@router.post("")
async def add(request: Request) -> JSONResponse:
    from app.core.incidents import enabled
    if not enabled():
        return JSONResponse(status_code=403, content={"error_key": "err.incidents_disabled"})
    b = await request.json()
    try:
        i = _store(request).add(str(b.get("tipo", "")), str(b.get("resumen", "")), herramienta=str(b.get("herramienta", "")),
                                accion=str(b.get("accion", "")), contexto=str(b.get("contexto", "")))
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})
    return JSONResponse({"id": i})


@router.get("/export")
async def export(request: Request):
    from app.core.incidents import enabled
    if not enabled():
        return JSONResponse(status_code=403, content={"error_key": "err.incidents_disabled"})
    return PlainTextResponse(_store(request).export_jsonl(), media_type="application/x-ndjson")
