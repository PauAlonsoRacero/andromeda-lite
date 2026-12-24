"""routes/commitments.py — NEW-42: compromisos con terceros (enviar, publicar, pagar, reservar, presupuestar).

GET    /api/commitments                → clases, lista manual de herramientas, plantillas y últimas decisiones (sin texto en claro)
POST   /api/commitments/classify {tool, description?, args?} → ¿es compromiso?, clase, origen y la tarjeta que se mostraría
PUT    /api/commitments/tools {tool, kind|null}             → clasificación manual (manda sobre el nombre y la descripción)
POST   /api/commitments/templates {kind, tools, allowed_recipients, max_amount, currency, context?, name?} → plantilla aprobada UNA vez
DELETE /api/commitments/templates/{id}

Solo la persona, desde la interfaz, cambia la lista o las plantillas; ninguna herramienta del agente las expone. Cambiar cualquiera
invalida las aprobaciones pendientes (la firma de la política incluye la del almacén de compromisos).
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from app.security import commitments
from app.routes.agent import _data_dir

router = APIRouter()


def _store() -> commitments.CommitmentStore:
    return commitments.CommitmentStore(_data_dir())


async def _body(request: Request) -> dict:
    try:
        b = await request.json()
    except ValueError:
        raise HTTPException(400, "cuerpo JSON no válido") from None
    if not isinstance(b, dict):
        raise HTTPException(400, "se esperaba un objeto")
    return b


@router.get("")
def overview(limit: int = 100) -> JSONResponse:
    st = _store()
    return JSONResponse({"kinds": list(commitments.KINDS), "tools": st.manual(), "templates": st.templates(), "log": st.log(limit)})


@router.post("/classify")
async def classify(request: Request) -> JSONResponse:
    b = await _body(request)
    tool = str(b.get("tool") or "")
    if not tool:
        raise HTTPException(400, "falta «tool»")
    ev = commitments.evaluate(tool, b.get("args") if isinstance(b.get("args"), dict) else {}, description=str(b.get("description") or ""),
                              st=_store())
    if not ev.is_commitment:
        return JSONResponse({"commitment": False})
    return JSONResponse({"commitment": True, "kind": ev.commitment.kind, "source": ev.source, "card": ev.commitment.as_card(),
                         "template": (ev.template or {}).get("id")})


@router.put("/tools")
async def set_tool(request: Request) -> JSONResponse:
    b = await _body(request)
    try:
        _store().set_tool(str(b.get("tool") or ""), b.get("kind"), approved_by="human", via="ui")
    except commitments.CommitmentError as exc:
        raise HTTPException(400, str(exc)) from exc
    return JSONResponse({"ok": True})


@router.post("/templates")
async def add_template(request: Request) -> JSONResponse:
    b = await _body(request)
    try:
        t = _store().add_template(b, approved_by="human", via="ui")
    except commitments.CommitmentError as exc:
        raise HTTPException(400, str(exc)) from exc
    return JSONResponse({"template": t})


@router.delete("/templates/{tid}")
def delete_template(tid: str) -> JSONResponse:
    if not _store().remove_template(tid):
        raise HTTPException(404, "plantilla no encontrada")
    return JSONResponse({"ok": True})
