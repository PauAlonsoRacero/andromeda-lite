"""routes/analyses.py — NEW-51: artefactos de análisis (script + entradas + salida + comprobación) y su reproducción.

GET  /api/analyses                    lista
GET  /api/analyses/{aid}              manifiesto completo con el código (lo que se ejecutó, con qué entradas y qué salió)
POST /api/analyses/{aid}/reproduce    vuelve a ejecutar el script guardado (mismo sandbox sin red) y compara la salida
Crear análisis solo lo hace el agente con la herramienta `run_analysis` (siempre con aprobación).
"""
from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from app.agent import code_analysis as ca

router = APIRouter()


def _err(code: str, status: int) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": code, "error_key": "err." + code})


@router.get("")
async def list_analyses() -> JSONResponse:
    return JSONResponse({"analyses": ca.list_all()})


@router.get("/{aid}")
async def get_analysis(aid: str) -> JSONResponse:
    m = ca.load(aid)
    return JSONResponse({"analysis": m}) if m else _err("analysis_not_found", 404)


@router.post("/{aid}/reproduce")
async def reproduce_analysis(aid: str) -> JSONResponse:
    try:
        return JSONResponse({"result": await ca.reproduce(aid)})
    except ca.AnalysisError as exc:
        return _err(exc.key, 404 if exc.key == "analysis_not_found" else 409)
