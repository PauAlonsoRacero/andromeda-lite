"""routes/memory_seed.py — NEW-65: asistente de siembra de la memoria (revisable y revertible).

POST   /api/memory-seed/scan {paths[], scope?, incognito?}   → propuestas con fuente, ámbito y fecha (NO escribe en la memoria)
GET    /api/memory-seed                                      → siembras (propuestas, aceptadas, deshechas)
POST   /api/memory-seed/{id}/accept {proposals[]}            → solo las elegidas entran, como inferidas
DELETE /api/memory-seed/{id}                                 → deshace la siembra entera (lo importado y sus derivados)
"""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.platform_support import paths as _paths

router = APIRouter()


def _ss():
    from app.memory.seed import SeedStore
    return SeedStore(_paths.data_dir())


def _err(code: int, key: str) -> JSONResponse:
    return JSONResponse(status_code=code, content={"error_key": key})


async def _body(request: Request) -> dict:
    try:
        b = await request.json()
    except ValueError:
        return {}
    return b if isinstance(b, dict) else {}


@router.post("/scan")
async def scan(request: Request) -> JSONResponse:
    import asyncio
    from app.security.sensitive_paths import is_sensitive
    b = await _body(request)
    if b.get("incognito"):
        return _err(409, "err.seed_incognito")
    scope = str(b.get("scope") or "global")
    if not (scope == "global" or (scope.startswith("project:") and 8 < len(scope) <= 90)):
        return _err(422, "err.bad_scope")
    paths = b.get("paths")
    if not isinstance(paths, list) or not 1 <= len(paths) <= 20:
        return _err(422, "err.seed_bad_path")
    rutas = []
    for p in paths:
        rp = Path(str(p)).expanduser()
        if not rp.is_absolute() or not rp.exists() or is_sensitive(rp):
            return _err(422, "err.seed_bad_path")
        rutas.append(rp)
    seed = await asyncio.to_thread(_ss().create, rutas, scope)
    return JSONResponse(seed)


@router.get("")
async def seeds() -> JSONResponse:
    return JSONResponse({"seeds": _ss().list()[::-1]})


@router.post("/{sid}/accept")
async def accept(request: Request, sid: str) -> JSONResponse:
    from app.memory import seed as sd
    store = getattr(request.app.state, "memory_store", None)
    if store is None:
        return _err(503, "err.memory_unavailable")
    b = await _body(request)
    ids = [str(x) for x in (b.get("proposals") or []) if isinstance(x, str)]
    try:
        return JSONResponse(await sd.accept(store, _ss(), sid, ids))
    except KeyError:
        return _err(404, "err.not_found")
    except ValueError:
        return _err(409, "err.seed_undone")


@router.delete("/{sid}")
async def undo(request: Request, sid: str) -> JSONResponse:
    from app.memory import seed as sd
    store = getattr(request.app.state, "memory_store", None)
    if store is None:
        return _err(503, "err.memory_unavailable")
    try:
        return JSONResponse(await sd.undo(store, _ss(), sid, _paths.data_dir()))
    except KeyError:
        return _err(404, "err.not_found")
