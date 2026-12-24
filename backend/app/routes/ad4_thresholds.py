"""ad4_thresholds.py — rutas de SOLO LECTURA de los umbrales certificados (DC-04). Prefijo /api/decision-thresholds."""
from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from app.core import confidence
from app.eval import thresholds

router = APIRouter(prefix="/api/decision-thresholds", tags=["decision-thresholds"])


@router.get("")
async def listar() -> dict:
    reg = thresholds.RegistroUmbrales.cargar(thresholds.ruta_por_defecto())
    return {"activo": confidence.garantias_activas(), "umbrales": reg.resumen()}


@router.get("/{tipo}")
async def detalle(tipo: str):
    reg = thresholds.RegistroUmbrales.cargar(thresholds.ruta_por_defecto())
    e = reg.detalle(tipo)
    if e is None:
        return JSONResponse({"error": "umbral_no_encontrado"}, status_code=404)
    return {"activo": confidence.garantias_activas(), **e}
