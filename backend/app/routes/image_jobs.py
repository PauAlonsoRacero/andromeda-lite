"""routes/image_jobs.py — cola de generación de imágenes (9.5). Todo local; sin ejecutable o modelo, `status` explica qué falta."""
from __future__ import annotations

from app.platform_support import paths as _paths
import os
from pathlib import Path

from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.responses import JSONResponse

from app.core.workspace import get_workspace_root
from app.media.image_gen import ImageBackend, ImageConfig, ImageError

router = APIRouter(prefix="/api/image-jobs", tags=["image-jobs"])


def _data_dir() -> Path:
    return _paths.data_dir()


def get_backend(request: Request) -> ImageBackend | None:
    """Un único ImageBackend por aplicación (una sola GPU). Se recrea si cambia la configuración en disco."""
    cfg_path = _data_dir() / "image_gen.json"
    cfg = ImageConfig.load(cfg_path)
    cur: ImageBackend | None = getattr(request.app.state, "image_backend", None)
    if cur is not None and (cur.cfg.binary, cur.cfg.model, cur.cfg.args_template) == (cfg.binary, cfg.model, cfg.args_template):
        return cur
    if cur is not None and any(j.status in ("queued", "running") for j in cur._jobs.values()):
        return cur                                   # no se tira una cola en marcha por un cambio de ajustes
    if cur is not None:
        cur.close()
    be = ImageBackend(cfg, get_workspace_root())
    request.app.state.image_backend = be
    return be


@router.get("/status")
async def status(request: Request) -> JSONResponse:
    return JSONResponse(get_backend(request).status())


@router.get("/jobs")
async def jobs(request: Request) -> JSONResponse:
    return JSONResponse({"jobs": get_backend(request).list()})


@router.post("/jobs")
async def submit(request: Request, body: dict = Body(...)) -> JSONResponse:
    try:
        j = get_backend(request).submit(str(body.get("prompt", "")), body.get("size"), body.get("seed"), body.get("steps"))
    except ImageError as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})
    return JSONResponse({"job": j.public()})


@router.get("/jobs/{job_id}")
async def one(job_id: str, request: Request) -> JSONResponse:
    j = get_backend(request).get(job_id)
    if j is None:
        raise HTTPException(404, "trabajo no encontrado")
    return JSONResponse({"job": j.public()})


@router.post("/jobs/{job_id}/cancel")
async def cancel(job_id: str, request: Request) -> JSONResponse:
    if not get_backend(request).cancel(job_id):
        raise HTTPException(404, "no hay un trabajo en curso con ese id")
    return JSONResponse({"cancelled": True})
