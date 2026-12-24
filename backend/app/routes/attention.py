"""routes/attention.py — NEW-90: bandeja de atención (solo lectura).

GET /api/attention?project=ID&conv=ID → lo que espera una decisión: aprobaciones del agente, de archivos/MCP y propuestas de siguiente
paso de la conversación indicada. Responder se hace en la ruta de origen (`respond_at`), con su autorización normal.
"""
from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

router = APIRouter(prefix="/api/attention", tags=["Attention"])


@router.get("")
def attention(request: Request, project: str = "", conv: str = "") -> JSONResponse:
    from app.core import attention as A
    from app.core import next_step as N
    from app.security import permissions as perm
    st = request.app.state
    jm = getattr(st, "agent_jobs", None)
    store = getattr(st, "chat_store", None)
    try:
        convs = store.list_conversations() if store is not None else []
    except Exception:                                    # noqa: BLE001 — sin almacén de chats: sin títulos ni proyectos
        convs = []
    try:
        pasos = N.store().list(conv[:128]) if conv else []
    except Exception:                                    # noqa: BLE001
        pasos = []
    return JSONResponse(A.collect(jobs=list(getattr(jm, "_jobs", {}).values()), convs=convs,
                                  approvals=perm.APPROVALS.list_pending(), next_steps=pasos,
                                  project=project[:128] or None))
