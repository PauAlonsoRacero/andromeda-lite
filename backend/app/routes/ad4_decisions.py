"""routes/ad4_decisions.py — rutas de SOLO LECTURA bajo /api/decisions (Adenda 4, DC-01/03/05).

Cableado pendiente (lo hace el orquestador, una línea en app/__init__.py junto al resto de routers):
    from app.routes import ad4_decisions as _ad4_decisions_routes; app.include_router(_ad4_decisions_routes.router)
"""
from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from app.core import decide as D
from app.core import decision_registry as reg

router = APIRouter(prefix="/api/decisions", tags=["decisiones"])


@router.get("")
async def listar() -> JSONResponse:
    return JSONResponse({"enabled": D.enabled(), "regla": "una decisión del modelo nunca concede permisos ni sustituye un control determinista",
                         "problemas": reg.validar(), "decisiones": [d.a_dict() for d in reg.todas()]})


@router.get("/calibracion")
async def calibracion() -> JSONResponse:
    from app.eval.calibration import CalibrationStore
    return JSONResponse({"enabled": D.enabled(), "registros": CalibrationStore().listar()})


@router.get("/sensibilidad")
async def sensibilidad() -> JSONResponse:
    from app.eval.sensitivity import SensitivityStore
    return JSONResponse({"enabled": D.enabled(), "informes": SensitivityStore().listar()})


@router.get("/{decision_id}")
async def una(decision_id: str) -> JSONResponse:
    d = reg.get(decision_id)
    if d is None:
        return JSONResponse({"error_key": "err.not_found", "error": "unknown decision"}, status_code=404)
    from app.eval.sensitivity import SensitivityStore
    return JSONResponse({**d.a_dict(), "sensibilidad": SensitivityStore().obtener(decision_id)})
