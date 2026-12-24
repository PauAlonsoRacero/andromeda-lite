"""Panel «Almacenamiento»: desglose por categorías, carpetas y limpieza acotada. Solo tamaños; nunca contenido."""
from __future__ import annotations

import asyncio

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from app.data import backup as bk
from app.core import storage_report as sr
from app.core.workspace import get_workspace_root
from app.ollama_resolver import ollama_url as _ollama_url

router = APIRouter(prefix="/api/storage", tags=["Storage"])
_FOLDERS = ("data", "workspace", "backups")


def _guard(request: Request) -> None:
    if getattr(request.app.state, "read_only_reason", None):
        raise HTTPException(503, "la app está en modo solo lectura")


async def _ollama_models(request: Request) -> dict:
    url = _ollama_url(request.app.state.settings)
    try:
        async with httpx.AsyncClient(timeout=3, trust_env=False) as c:
            r = await c.get(f"{url.rstrip('/')}/api/tags")
        if r.status_code != 200:
            return {"reachable": False, "models": [], "bytes": 0}
        ms = [{"name": m.get("name"), "size": int(m.get("size") or 0)} for m in r.json().get("models", [])]
        ms.sort(key=lambda m: m["size"], reverse=True)
        return {"reachable": True, "models": ms, "bytes": sum(m["size"] for m in ms)}
    except Exception:                                    # noqa: BLE001
        return {"reachable": False, "models": [], "bytes": 0}


@router.get("/report")
async def report(request: Request) -> JSONResponse:
    base = bk.data_dir(request.app)
    root = get_workspace_root()
    data, ws, models = await asyncio.gather(asyncio.to_thread(sr.data_report, base), asyncio.to_thread(sr.workspace_report, root), _ollama_models(request))
    return JSONResponse({
        "data_dir": str(base), "workspace_dir": str(root), "backups_dir": str(bk.backups_dir(request.app)),
        "data": data, "workspace": ws, "models": models, "disk": sr.disk_report(base),
        "backups": bk.list_backups(request.app),
    })


@router.post("/delete-model")
async def delete_model(request: Request) -> JSONResponse:
    """Borra un modelo LLM instalado en Ollama para liberar disco. Solo nombres que Ollama lista; exige `confirm`."""
    _guard(request)
    try:
        body = await request.json()
    except Exception:                                    # noqa: BLE001
        body = {}
    name = str((body or {}).get("name") or "").strip()
    if not name or len(name) > 200:
        raise HTTPException(400, "falta el nombre del modelo")
    if (body or {}).get("confirm") is not True:
        raise HTTPException(400, "hay que confirmar el borrado")
    listed = await _ollama_models(request)
    if not listed["reachable"]:
        raise HTTPException(503, "Ollama no responde: no se puede borrar ahora")
    found = next((m for m in listed["models"] if m["name"] == name), None)
    if found is None:
        raise HTTPException(404, "ese modelo no está instalado")
    url = _ollama_url(request.app.state.settings)
    try:
        async with httpx.AsyncClient(timeout=30, trust_env=False) as c:
            r = await c.request("DELETE", f"{url.rstrip('/')}/api/delete", json={"model": name})
    except Exception as exc:                             # noqa: BLE001
        raise HTTPException(502, f"Ollama no pudo borrarlo: {exc}") from exc
    if r.status_code >= 400:
        raise HTTPException(502, f"Ollama respondió {r.status_code}")
    return JSONResponse({"deleted": name, "bytes_freed": found["size"]})


@router.post("/prune-backups")
async def prune_backups(request: Request) -> JSONResponse:
    _guard(request)
    try:
        body = await request.json()
    except ValueError:
        body = {}
    keep = int((body or {}).get("keep", 5))
    return JSONResponse({"success": True, **sr.prune_backups(bk.backups_dir(request.app), keep=keep)})


@router.post("/empty-trash")
async def empty_trash(request: Request) -> JSONResponse:
    """Vacía la papelera interna del workspace (lo borrado desde Andromeda). Pide confirmación explícita."""
    _guard(request)
    try:
        body = await request.json()
    except ValueError:
        body = {}
    if (body or {}).get("confirm") is not True:
        raise HTTPException(400, "falta la confirmación")
    return JSONResponse({"success": True, **sr.empty_trash(get_workspace_root())})


@router.post("/open-folder")
async def open_folder(request: Request) -> JSONResponse:
    """Abre en el explorador una de las carpetas de Andromeda. Solo nombres de una lista fija: nunca una ruta que mande el cliente."""
    body = await request.json()
    which = str((body or {}).get("which") or "")
    if which not in _FOLDERS:
        raise HTTPException(400, "carpeta desconocida")
    path = {"data": bk.data_dir(request.app), "workspace": get_workspace_root(), "backups": bk.backups_dir(request.app)}[which]
    return JSONResponse({"opened": sr.open_in_file_manager(path), "path": str(path)})
