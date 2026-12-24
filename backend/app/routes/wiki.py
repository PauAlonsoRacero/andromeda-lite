"""routes/wiki.py — NEW-36: wiki nocturna con procedencia, aprobación y corrección.

GET  /api/wiki/config                     → consentimiento, fuentes elegidas, ámbito, hora y última pasada
PUT  /api/wiki/config {consent?, sources?, scope?, hour?}   (quitar una fuente retira sus páginas)
POST /api/wiki/build                      → genera borradores ahora (igual que la pasada nocturna; no publica)
GET  /api/wiki/pages                      → todas las páginas con su estado y borrador
GET  /api/wiki/search?q=&scope=           → solo publicadas/editadas y con fuentes vivas (NEW-22)
GET  /api/wiki/pages/{id}/sources/{n}     → abre la fuente n de la página
POST /api/wiki/pages/{id}/approve | /reject
PUT  /api/wiki/pages/{id} {body}          → corrección de la persona (no añade apoyo ni toca la memoria)
"""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.platform_support import paths as _paths
from app.memory import wiki as wk

router = APIRouter()


def _cs(request: Request):
    return getattr(request.app.state, "chat_store", None)


def _nf() -> JSONResponse:
    return JSONResponse(status_code=404, content={"error_key": "err.not_found"})


async def _body(request: Request) -> dict:
    try:
        b = await request.json()
    except ValueError:
        return {}
    return b if isinstance(b, dict) else {}


@router.get("/config")
async def get_config() -> JSONResponse:
    return JSONResponse(wk.load_config(_paths.data_dir()))


@router.put("/config")
async def put_config(request: Request) -> JSONResponse:
    try:
        return JSONResponse(wk.save_config(_paths.data_dir(), await _body(request)))
    except ValueError as exc:
        return JSONResponse(status_code=422, content={"error_key": "err.invalid_request", "detail": str(exc)})


@router.post("/build")
async def build(request: Request) -> JSONResponse:
    r = await asyncio.to_thread(wk.build, _paths.data_dir(), _cs(request))
    if r.get("skipped") == "no_consent":
        return JSONResponse(status_code=409, content={"error_key": "err.wiki_no_consent", **r})
    return JSONResponse(r)


@router.get("/pages")
async def list_pages() -> JSONResponse:
    return JSONResponse({"pages": wk.pages(_paths.data_dir())})


@router.get("/search")
async def search(request: Request, q: str = "", scope: str | None = None, k: int = 5) -> JSONResponse:
    if scope is not None and not (scope == "global" or scope.startswith(("project:", "only:project:"))):
        return JSONResponse(status_code=422, content={"error_key": "err.bad_scope"})
    rr = await asyncio.to_thread(wk.search, _paths.data_dir(), q, scope=scope, k=max(1, min(int(k), 20)), chat_store=_cs(request))
    return JSONResponse(rr.as_dict())


@router.get("/pages/{pid}/sources/{n}")
async def open_source(request: Request, pid: str, n: int) -> JSONResponse:
    r = await asyncio.to_thread(wk.open_source, _paths.data_dir(), pid, n, _cs(request))
    if r is None:
        return _nf()
    if not r["available"]:
        return JSONResponse(status_code=410, content={"error_key": "err.wiki_source_gone", **r})
    return JSONResponse(r)


@router.post("/pages/{pid}/approve")
async def approve(pid: str) -> JSONResponse:
    p = wk.approve(_paths.data_dir(), pid)
    return JSONResponse(p) if p else _nf()


@router.post("/pages/{pid}/reject")
async def reject(pid: str) -> JSONResponse:
    p = wk.reject(_paths.data_dir(), pid)
    return JSONResponse(p) if p else _nf()


@router.put("/pages/{pid}")
async def edit(request: Request, pid: str) -> JSONResponse:
    body = str((await _body(request)).get("body") or "").strip()
    if not body:
        return JSONResponse(status_code=422, content={"error_key": "err.invalid_request"})
    p = wk.edit(_paths.data_dir(), pid, body)
    return JSONResponse(p) if p else _nf()
