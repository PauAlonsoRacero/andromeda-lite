"""code_lease.py — ACC-03 / D5: estado de la reserva de una carpeta de Code (una sola tarea que escribe por carpeta)."""
from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from app.routes.code import _data_dir, _root

router = APIRouter()


@router.get("/folders/{fid}/lease")
async def folder_lease(fid: str) -> JSONResponse:
    """{busy, holder: {job_id, title, mode, origin, started, same_app}}. 410 si la carpeta ya no existe, 404 si no está registrada."""
    from app.execution.folder_lease import status_json
    return JSONResponse(status_json(_data_dir(), _root(fid)))
