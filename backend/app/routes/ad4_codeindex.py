"""routes/ad4_codeindex.py — IX-02/03: índice estructural de código y mapa con ranking (solo lectura salvo `update`/`reset`).

EXPERIMENTAL y apagado de serie (`ANDROMEDA_CODE_INDEX=1`): sin activar, todas las rutas responden `{"enabled": false}` y no leen nada.
Rutas bajo /api/code-index (cableado pendiente en app/__init__.py: `app.include_router(ad4_codeindex.router)`):
  GET  /status?project=ID            estadísticas del índice
  POST /update?project=ID            actualiza (incremental por hash); body opcional {"paths": [...]} por evento de archivo
  GET  /symbol?project=ID&name=X     buscar_simbolo
  GET  /map?project=ID&q=...&budget= vista previa del mapa con ranking (presupuesto en tokens; `num_ctx` opcional para derivarlo)
  GET  /doctor?project=ID            archivos no analizables / omitidos (formato de comprobaciones de core/doctor)
  POST /reset?project=ID             reversión: borra el índice (regenerable)
"""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

router = APIRouter(prefix="/api/code-index", tags=["Code"])


def _open(project: str):
    from app.code import index_store as ix
    if not ix.enabled():
        return None
    from app.memory import projects
    try:
        root = projects.project_root((project or "").strip()[:128])
    except projects.ProjectError as exc:
        raise HTTPException(400, str(exc)) from exc
    return ix.CodeIndex(root)


def _off() -> JSONResponse:
    return JSONResponse({"enabled": False, "reason": "desactivado (ANDROMEDA_CODE_INDEX)"})


@router.get("/status")
async def status(project: str = "") -> JSONResponse:
    idx = _open(project)
    if idx is None:
        return _off()
    try:
        return JSONResponse({"enabled": True, **idx.stats()})
    finally:
        idx.close()


@router.post("/update")
async def update(request: Request, project: str = "") -> JSONResponse:
    idx = _open(project)
    if idx is None:
        return _off()
    try:
        body = await request.json()
    except ValueError:
        body = {}
    paths = body.get("paths") if isinstance(body, dict) and isinstance(body.get("paths"), list) else None
    try:
        res = await asyncio.to_thread(idx.update, [str(p) for p in paths][:500] if paths is not None else None)
        return JSONResponse({"enabled": True, **res})
    finally:
        idx.close()


@router.get("/symbol")
async def symbol(project: str = "", name: str = "", kind: str = "") -> JSONResponse:
    idx = _open(project)
    if idx is None:
        return _off()
    try:
        await asyncio.to_thread(idx.update)
        return JSONResponse({"enabled": True, "results": idx.find_symbols(name[:200], kind or None)})
    finally:
        idx.close()


@router.get("/map")
async def repo_map(project: str = "", q: str = "", budget: int = 0, num_ctx: int = 0, open: str = "") -> JSONResponse:   # noqa: A002
    idx = _open(project)
    if idx is None:
        return _off()
    from app.code import index_rank as rk
    try:
        await asyncio.to_thread(idx.update)
        b = budget if budget > 0 else (rk.budget_from_context(num_ctx) if num_ctx > 0 else 1024)
        m = await asyncio.to_thread(rk.build_map, idx, q[:2000], [p for p in open.split(",") if p][:50], min(b, 8192))
        return JSONResponse({"enabled": True, **m})
    finally:
        idx.close()


@router.get("/doctor")
async def doctor(project: str = "") -> JSONResponse:
    idx = _open(project)
    if idx is None:
        return _off()
    from app.code import index_store as ix
    try:
        return JSONResponse({"enabled": True, "checks": ix.doctor_checks(idx)})
    finally:
        idx.close()


@router.post("/reset")
async def reset(project: str = "") -> JSONResponse:
    idx = _open(project)
    if idx is None:
        return _off()
    try:
        idx.reset()
        return JSONResponse({"enabled": True, "reset": True})
    finally:
        idx.close()
