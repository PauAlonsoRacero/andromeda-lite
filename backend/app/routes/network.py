"""Panel de red (§4.16-5): qué conexiones salientes hace Andromeda y el modo «Sin red»."""
from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.security.netpolicy import policy

router = APIRouter(prefix="/api/network", tags=["Network"])


@router.get("/log")
async def log(limit: int = 100) -> JSONResponse:
    return JSONResponse({"offline": policy.offline(), "connections": policy.log(min(max(limit, 1), 500))})


@router.delete("/log")
async def clear_log() -> JSONResponse:
    policy.clear()
    return JSONResponse({"success": True})


@router.get("/status")
async def status(request: Request) -> JSONResponse:
    from app.platform_support.flags import get_flag
    s = request.app.state.settings
    return JSONResponse({"offline": policy.offline(), "offline_mode": get_flag(s, "andromeda_offline_mode"),
                         "egress_enabled": get_flag(s, "andromeda_network_egress")})


@router.get("/offline-report")
async def offline_report() -> JSONResponse:
    """AND-31: qué no está disponible en «Sin red», qué sigue funcionando y qué intentos se rechazaron (solo lectura)."""
    from app.core.offline_diag import report
    return JSONResponse(report(policy))
