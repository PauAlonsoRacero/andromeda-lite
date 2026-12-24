"""routes/memory_review.py — NEW-11: propuestas de la revisión periódica de la memoria.

GET  /api/memory-review[?seen=1]        → propuestas pendientes, configuración, estado de la última pasada y avisos sin ver
POST /api/memory-review/run {use_model?: bool}  → «Revisar ahora» (PMN-002): mismas restricciones, cuota; status done|unchanged|busy|cooldown|cancelled|failed
POST /api/memory-review/run/cancel              → cancela la revisión manual en curso
POST /api/memory-review/{id}/apply      → aplica una propuesta (revisa el bloque en ese momento; `obsolete` si ya no existe)
POST /api/memory-review/{id}/reject     → la descarta (no vuelve a proponerse)
PUT  /api/memory-review/config {enabled?, every_h?, notify?}
GET  /api/memory-review/policy[?mode=&incognito=] → política de memoria efectiva (PMN-006: historial/búsqueda/lectura/escritura) y presets
GET  /api/memory-review/scope/{project_id}      → {read_global} (PMN-005: ¿el proyecto lee la memoria global?)
PUT  /api/memory-review/scope/{project_id} {read_global: bool}
GET  /api/memory-review/promote/{block_id}      → vista previa de promover un recuerdo de proyecto a global (no escribe)
POST /api/memory-review/promote/{block_id} {confirm: true} → copia a global con procedencia (sin confirm → 400)
"""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.platform_support import paths as _paths

router = APIRouter()


def _rs():
    from app.memory.review import ReviewStore
    return ReviewStore(_paths.data_dir())


@router.get("")
async def review_list(request: Request, seen: bool = False) -> JSONResponse:
    from app.memory import consolidation_job as cj, review as rv
    rs = _rs()
    store = getattr(request.app.state, "memory_store", None)
    out = {"proposals": rs.list(status="proposed"), "config": rv.load_config(_paths.data_dir()), "unseen": rs.unseen(),
           "last_run": cj.status().get(cj._clave(store)) if store is not None else None,
           "status": cj.describe(store)}                       # PMN-002: estado explicable (estado, motivo, próxima elegibilidad, qué se revisó)
    if seen:                                            # la interfaz marca vistas al abrir el panel (lectura pura sin ?seen)
        rs.mark_seen()
    return JSONResponse(out)


@router.post("/{pid}/apply")
async def review_apply(request: Request, pid: str) -> JSONResponse:
    from app.memory import review as rv
    store = getattr(request.app.state, "memory_store", None)
    if store is None:
        return JSONResponse(status_code=503, content={"error_key": "err.memory_unavailable"})
    try:
        p = await asyncio.to_thread(rv.apply, store, _rs(), pid)
    except KeyError:
        return JSONResponse(status_code=404, content={"error_key": "err.not_found"})
    return JSONResponse(p)


@router.post("/{pid}/reject")
async def review_reject(pid: str) -> JSONResponse:
    rs = _rs()
    p = rs.get(pid)
    if p is None:
        return JSONResponse(status_code=404, content={"error_key": "err.not_found"})
    if p["status"] == "proposed":
        p = rs.set_status(pid, "rejected")
    return JSONResponse(p)


@router.put("/config")
async def review_config(request: Request) -> JSONResponse:
    from app.memory import review as rv
    try:
        b = await request.json()
        if not isinstance(b, dict):
            raise ValueError
        cfg = rv.save_config(_paths.data_dir(), b)
    except ValueError:
        return JSONResponse(status_code=422, content={"error_key": "err.invalid_request"})
    return JSONResponse({"config": cfg})


@router.get("/scope/{project_id}")
async def scope_get(project_id: str) -> JSONResponse:
    from app.memory import scope_policy as sp
    return JSONResponse(sp.get(_paths.data_dir(), project_id))


@router.put("/scope/{project_id}")
async def scope_put(project_id: str, request: Request) -> JSONResponse:
    from app.memory import scope_policy as sp
    try:
        b = await request.json()
        return JSONResponse(sp.set_read_global(_paths.data_dir(), project_id, b.get("read_global") if isinstance(b, dict) else None))
    except ValueError:
        return JSONResponse(status_code=422, content={"error_key": "err.invalid_request"})


@router.get("/promote/{block_id}")
async def promote_preview(request: Request, block_id: str) -> JSONResponse:
    from app.memory import scope_policy as sp
    store = getattr(request.app.state, "memory_store", None)
    if store is None:
        return JSONResponse(status_code=503, content={"error_key": "err.memory_unavailable"})
    try:
        return JSONResponse(await asyncio.to_thread(sp.promote_preview, store, block_id))
    except KeyError:
        return JSONResponse(status_code=404, content={"error_key": "err.not_found"})
    except ValueError:
        return JSONResponse(status_code=422, content={"error_key": "err.invalid_request"})


@router.post("/promote/{block_id}")
async def promote_apply(request: Request, block_id: str) -> JSONResponse:
    from app.memory import scope_policy as sp
    store = getattr(request.app.state, "memory_store", None)
    if store is None:
        return JSONResponse(status_code=503, content={"error_key": "err.memory_unavailable"})
    try:
        b = await request.json()
        nid = await asyncio.to_thread(sp.promote, store, block_id, confirm=bool(isinstance(b, dict) and b.get("confirm") is True))
    except KeyError:
        return JSONResponse(status_code=404, content={"error_key": "err.not_found"})
    except PermissionError:
        return JSONResponse(status_code=400, content={"error_key": "err.confirmation_required"})
    except ValueError:
        return JSONResponse(status_code=422, content={"error_key": "err.invalid_request"})
    return JSONResponse({"id": nid, "scope": "global"})


@router.get("/policy")
async def policy_get(mode: str | None = None, incognito: bool = False) -> JSONResponse:
    from app.memory import policy as mp
    return JSONResponse({"effective": mp.resolve(mode, incognito).chip(), "presets": {k: mp.resolve(k).chip() for k in mp.PRESETS}})


@router.post("/run")
async def review_run(request: Request) -> JSONResponse:
    from app.memory import consolidation_job as cj
    store = getattr(request.app.state, "memory_store", None)
    try:
        b = await request.json()
    except ValueError:
        b = {}
    use_model = not (isinstance(b, dict) and b.get("use_model") is False)
    return JSONResponse(await cj.run_now(request.app, use_model=use_model, store=store))


@router.post("/run/cancel")
async def review_run_cancel(request: Request) -> JSONResponse:
    from app.memory import consolidation_job as cj
    store = getattr(request.app.state, "memory_store", None)
    return JSONResponse({"cancelled": bool(store is not None and cj.cancel_run(store))})
