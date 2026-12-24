"""routes/channels.py — NEW-12: canal de Telegram (solo la persona, desde la interfaz).

GET    /api/channels/telegram                 → estado (sin token), emparejados, tareas recientes
PUT    /api/channels/telegram/token {token}   → guarda el token del bot en el almacén de secretos
PUT    /api/channels/telegram {enabled?, groups?, attachments?, per_minute?, per_day?, permissions?{files}}
POST   /api/channels/telegram/pair            → código de un solo uso (10 min) para enviar «/pair CÓDIGO» al bot
DELETE /api/channels/telegram/paired/{chat_id}
POST   /api/channels/telegram/revoke          → borra el token y vacía la lista blanca
DELETE /api/channels/telegram                 → elimina el canal (solo su archivo y su token)
"""
from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.control_plane import telegram as T

router = APIRouter()


def _ch() -> T.TelegramChannel:
    return T.channel()


def _err(exc: T.ChannelError) -> JSONResponse:
    return JSONResponse(status_code=400, content={"error": True, "error_key": exc.key})


async def _body(request: Request) -> dict:
    try:
        b = await request.json()
    except ValueError:
        return {}
    return b if isinstance(b, dict) else {}


@router.get("/telegram")
def state() -> JSONResponse:
    return JSONResponse(_ch().public())


@router.put("/telegram/token")
async def set_token(request: Request) -> JSONResponse:
    try:
        ch = _ch()
        ch.set_token(str((await _body(request)).get("token") or ""))
        return JSONResponse(ch.public())
    except T.ChannelError as exc:
        return _err(exc)


@router.put("/telegram")
async def configure(request: Request) -> JSONResponse:
    try:
        return JSONResponse(_ch().configure(await _body(request)))
    except T.ChannelError as exc:
        return _err(exc)


@router.post("/telegram/pair")
def pair() -> JSONResponse:
    try:
        return JSONResponse({"pairing": _ch().start_pairing()})
    except T.ChannelError as exc:
        return _err(exc)


@router.delete("/telegram/paired/{chat_id}")
def unpair(chat_id: int) -> JSONResponse:
    ch = _ch()
    ch.unpair(chat_id)
    return JSONResponse(ch.public())


@router.post("/telegram/revoke")
def revoke() -> JSONResponse:
    ch = _ch()
    ch.revoke()
    return JSONResponse(ch.public())


@router.delete("/telegram")
def delete() -> JSONResponse:
    _ch().delete()
    return JSONResponse({"ok": True})
