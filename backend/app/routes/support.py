"""routes/support.py — Informe para soporte (§4.16-6): vista previa y descarga del .zip saneado."""
from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from app.core import support_report as sr

router = APIRouter(prefix="/api/support", tags=["Support"])


@router.get("/preview")
async def preview(request: Request) -> JSONResponse:
    return JSONResponse(await sr.preview(request.app))


@router.post("/export")
async def export(request: Request) -> Response:
    data = await sr.build_zip(request.app)
    return Response(data, media_type="application/zip",
                    headers={"Content-Disposition": 'attachment; filename="andromeda-soporte.zip"'})


@router.post("/save")
async def save(request: Request) -> JSONResponse:
    """Guarda el .zip en la carpeta de datos (las descargas por Blob no funcionan en la app de escritorio)."""
    import time

    from app.data import backup as bk
    d = bk.data_dir(request.app) / "support"
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"andromeda-soporte-{time.strftime('%Y%m%d-%H%M%S')}.zip"
    f.write_bytes(await sr.build_zip(request.app))
    return JSONResponse({"success": True, "path": str(f), "size": f.stat().st_size})
