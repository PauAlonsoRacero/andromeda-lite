"""routes/conventions.py — NEW-45: convenciones de otros agentes como reglas del proyecto (con diff y reversibles).

GET    /api/conventions/{project_id}?folder=          → archivos detectados (proyecto y carpeta elegida) e importaciones activas
POST   /api/conventions/{project_id}/preview {source, folder?}       → texto filtrado, ignorado con motivo, reglas sugeridas, diff, huella
POST   /api/conventions/{project_id} {source, folder?, fingerprint}  → importa SOLO lo que se previsualizó
DELETE /api/conventions/{project_id}/{import_id}                    → retira la importación (vuelve el estado previo)
Nada de esto cambia permisos ni políticas: las reglas sugeridas se activan aparte, desde /api/rules, si la persona quiere.
"""
from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.memory import conventions as cv
from app.memory.projects import ProjectError

router = APIRouter()


def _err(code: int, key: str) -> JSONResponse:
    return JSONResponse(status_code=code, content={"error_key": f"err.{key}"})


async def _body(request: Request) -> dict:
    try:
        b = await request.json()
    except ValueError:
        return {}
    return b if isinstance(b, dict) else {}


def _run(fn):
    try:
        return JSONResponse(fn())
    except cv.ConventionError as exc:
        return _err(409 if exc.code == "conv_changed" else 422, exc.code)
    except ProjectError:
        return _err(422, "invalid_request")


@router.get("/{project_id}")
async def detect(project_id: str, folder: str | None = None) -> JSONResponse:
    return _run(lambda: {"found": cv.detect(project_id, folder), "imports": cv.imports(project_id)})


@router.post("/{project_id}/preview")
async def preview(request: Request, project_id: str) -> JSONResponse:
    b = await _body(request)
    return _run(lambda: cv.preview(project_id, str(b.get("source") or ""), b.get("folder") or None))


@router.post("/{project_id}")
async def apply(request: Request, project_id: str) -> JSONResponse:
    b = await _body(request)
    return _run(lambda: cv.apply(project_id, str(b.get("source") or ""), str(b.get("fingerprint") or ""), b.get("folder") or None))


@router.delete("/{project_id}/{import_id}")
async def remove(project_id: str, import_id: str) -> JSONResponse:
    try:
        ok = cv.remove(project_id, import_id)
    except ProjectError:
        return _err(422, "invalid_request")
    return JSONResponse({"removed": True}) if ok else _err(404, "not_found")
