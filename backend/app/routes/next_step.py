"""routes/next_step.py — NEW-02: propuestas de siguiente paso (ver core/next_step.py).

GET  /api/next-step?conv=ID              → propuestas vigentes de esa conversación (solo lectura)
POST /api/next-step/{pid}/dismiss        → descarta (no ejecuta nada)
POST /api/next-step/{pid}/accept {conv}  → NO ejecuta: devuelve la operación con argumentos actuales para la autorización normal
PUT  /api/next-step/prefs {enabled?, per_hour?, quiet?, mute?{trigger, minutes}}   (versionado: NEW-71)
POST /api/next-step/{pid}/postpone {minutes} → «más tarde» (no ejecuta nada)
GET  /api/next-step/rules                → desenlaces por disparador y reglas de silencio PROPUESTAS (no aplicadas)
POST /api/next-step/prefs/revert {version} → vuelve a una versión anterior de las reglas
"""
from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.core import next_step as N

router = APIRouter()


def _err(exc: N.NextStepError) -> JSONResponse:
    return JSONResponse(status_code=exc.status, content={"error": True, "error_key": exc.key})


async def _body(request: Request) -> dict:
    try:
        b = await request.json()
    except ValueError:
        return {}
    return b if isinstance(b, dict) else {}


@router.get("")
def listar(conv: str = "") -> JSONResponse:
    s, conv = N.store(), conv[:128]                   # sin efectos: las de otras conversaciones no se ven ni se aceptan (stale)
    return JSONResponse({"items": s.list(conv) if conv else [], "prefs": s.prefs(), "triggers": sorted(N.TRIGGERS)})


@router.put("/prefs")
async def prefs(request: Request) -> JSONResponse:
    try:
        return JSONResponse(N.store().set_prefs(await _body(request)))
    except N.NextStepError as exc:
        return _err(exc)


@router.post("/{pid}/dismiss")
def dismiss(pid: str) -> JSONResponse:
    N.store().dismiss(pid[:32])
    return JSONResponse({"ok": True, "executed": False})


@router.post("/{pid}/accept")
async def accept(pid: str, request: Request) -> JSONResponse:
    try:
        return JSONResponse(N.store().accept(pid[:32], str((await _body(request)).get("conv") or "")[:128]))
    except N.NextStepError as exc:
        return _err(exc)


@router.post("/{pid}/postpone")
async def postpone(pid: str, request: Request) -> JSONResponse:
    try:
        m = (await _body(request)).get("minutes", 60)
        return JSONResponse(N.store().postpone(pid[:32], m if isinstance(m, int) else -1))
    except N.NextStepError as exc:
        return _err(exc)


@router.get("/rules")
def rules() -> JSONResponse:
    s = N.store()
    return JSONResponse({"outcomes": s.outcomes(), "proposals": s.rule_proposals(), "prefs": s.prefs()})


@router.post("/prefs/revert")
async def revert(request: Request) -> JSONResponse:
    v = (await _body(request)).get("version")
    if not isinstance(v, int):
        return _err(N.NextStepError("err.invalid_request"))
    try:
        return JSONResponse(N.store().revert_prefs(v))
    except N.NextStepError as exc:
        return _err(exc)
