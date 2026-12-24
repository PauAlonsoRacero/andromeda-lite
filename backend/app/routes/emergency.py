"""POST /api/emergency/stop — «detener todo» (Fase 18.3).

Cancela las tareas del agente en curso, cierra los conectores MCP (procesos hijos con sus variables de entorno/credenciales) y deja una
entrada en la cadena de auditoría. NO borra secretos guardados en el llavero (sería destructivo y no pedido): quedan cerrados los
procesos que los tenían en memoria. Local: no hace ninguna llamada de red."""
from __future__ import annotations

from app.platform_support import paths as _paths
import os
import time
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

router = APIRouter(prefix="/api/emergency", tags=["Emergency"])


@router.post("/stop")
async def stop_all(request: Request) -> JSONResponse:
    st = request.app.state
    jm = getattr(st, "agent_jobs", None)
    jobs = jm.cancel_all() if jm is not None and hasattr(jm, "cancel_all") else 0
    mcp = 0
    mgr = getattr(st, "mcp_manager", None)
    if mgr is not None:
        try:
            mcp = await mgr.disconnect_all()
        except Exception:                                             # noqa: BLE001 — parar todo no debe fallar a medias
            mcp = 0
    audited = False
    try:
        from app.observability.audit_chain import AuditChain
        dd = _paths.data_dir()
        AuditChain(dd).append({"type": "emergency_stop", "jobs_cancelled": jobs, "mcp_closed": mcp, "ts": time.time()})
        audited = True
    except Exception:                                                 # noqa: BLE001
        pass
    return JSONResponse({"ok": True, "jobs_cancelled": jobs, "mcp_closed": mcp, "audited": audited})
