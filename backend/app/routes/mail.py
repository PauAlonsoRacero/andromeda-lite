"""routes/mail.py — NEW-16/37/68: correo IMAP+SMTP con identidad propia del agente y envío SIEMPRE aprobado por una persona.

GET    /api/mail                                → cuentas (sin secretos), borradores y guía de identidad dedicada
POST   /api/mail/accounts {address, imap_host, imap_port?, smtp_host, smtp_port?, username?, password, identity?, send_enabled?}
PUT    /api/mail/accounts/{id} {send_enabled}
POST   /api/mail/accounts/{id}/revoke           → borra la contraseña de aplicación y corta el acceso (solo esa cuenta)
DELETE /api/mail/accounts/{id}
POST   /api/mail/accounts/{id}/fetch            → descarga (solo lectura) y triaje local
GET    /api/mail/accounts/{id}/messages         → copia local con triaje
POST   /api/mail/drafts {account, to, subject, body, cc?} | {account, reply_to_uid}
PUT    /api/mail/drafts/{id}                    → editar (anula la aprobación pendiente)
DELETE /api/mail/drafts/{id}
POST   /api/mail/drafts/{id}/prepare            → tarjeta (de, para, cc, asunto, cuerpo) + huella
POST   /api/mail/drafts/{id}/send {fingerprint} → envía si la huella sigue igual (una vez)
POST   /api/mail/drafts/{id}/reconcile          → resultado desconocido: busca en enviados (nunca reenvía)
POST   /api/mail/drafts/{id}/reopen             → resultado desconocido → borrador, a petición de la persona
GET    /api/mail/audit                          → registro con identidad (sin contenido)
Errores: {"error_key": "err.mail_*"}. Ninguna herramienta del agente llega a estas rutas de envío.
"""
from __future__ import annotations

import asyncio
from dataclasses import asdict

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.core import mail as M

router = APIRouter()

_STATUS = {"err.mail_no_account": 404, "err.mail_no_draft": 404, "err.mail_no_message": 404, "err.mail_revoked": 403,
           "err.mail_expired": 403, "err.mail_not_shared": 403, "err.mail_send_disabled": 403, "err.mail_human_only": 403,
           "err.mail_approval_stale": 409, "err.mail_bad_state": 409, "err.mail_auth": 401, "err.mail_unreachable": 502,
           "err.mail_malformed": 502, "err.offline_mode": 503, "err.mail_private_host": 400}


def _svc() -> M.MailService:
    return M.service()


def _err(exc: M.MailError) -> JSONResponse:
    return JSONResponse(status_code=_STATUS.get(exc.key, 400), content={"error": True, "error_key": exc.key})


async def _body(request: Request) -> dict:
    try:
        b = await request.json()
    except ValueError:
        return {}
    return b if isinstance(b, dict) else {}


def _bad() -> JSONResponse:
    return JSONResponse(status_code=400, content={"error": True, "error_key": "err.invalid_request"})


@router.get("")
def overview() -> JSONResponse:
    s = _svc()
    return JSONResponse({"accounts": [a.public() for a in s.accounts()], "drafts": [asdict(d) for d in s.drafts()],
                         "identities": list(M.IDENTITIES)})


@router.post("/accounts")
async def connect(request: Request) -> JSONResponse:
    b = await _body(request)
    try:
        acc = _svc().connect(b, str(b.get("password") or ""))
    except M.MailError as exc:
        return _err(exc)
    except ValueError:
        return _bad()
    return JSONResponse({"account": acc.public()})


@router.put("/accounts/{aid}")
async def update_account(aid: str, request: Request) -> JSONResponse:
    b = await _body(request)
    if "send_enabled" not in b:
        return _bad()
    try:
        return JSONResponse({"account": _svc().set_send_enabled(aid, bool(b["send_enabled"])).public()})
    except M.MailError as exc:
        return _err(exc)


@router.post("/accounts/{aid}/revoke")
def revoke(aid: str) -> JSONResponse:
    try:
        return JSONResponse({"account": _svc().revoke(aid).public()})
    except M.MailError as exc:
        return _err(exc)


@router.delete("/accounts/{aid}")
def remove(aid: str) -> JSONResponse:
    try:
        _svc().remove(aid)
    except M.MailError as exc:
        return _err(exc)
    return JSONResponse({"ok": True})


@router.post("/accounts/{aid}/fetch")
async def fetch(aid: str, limit: int = 20) -> JSONResponse:
    s = _svc()
    try:
        return JSONResponse(await asyncio.to_thread(s.fetch, aid, limit=limit))
    except M.MailError as exc:
        return _err(exc)


@router.get("/accounts/{aid}/messages")
def messages(aid: str) -> JSONResponse:
    try:
        return JSONResponse(_svc().cached(aid))
    except M.MailError as exc:
        return _err(exc)


@router.post("/drafts")
async def create_draft(request: Request) -> JSONResponse:
    b = await _body(request)
    s = _svc()
    try:
        if b.get("reply_to_uid"):
            d = s.reply_draft(str(b.get("account") or ""), str(b["reply_to_uid"]))
        else:
            d = s.create_draft(str(b.get("account") or ""), to=b.get("to"), subject=str(b.get("subject") or ""),
                               body=str(b.get("body") or ""), cc=b.get("cc"))
    except M.MailError as exc:
        return _err(exc)
    return JSONResponse({"draft": asdict(d)})


@router.put("/drafts/{did}")
async def update_draft(did: str, request: Request) -> JSONResponse:
    b = await _body(request)
    try:
        return JSONResponse({"draft": asdict(_svc().update_draft(did, {k: b[k] for k in ("to", "cc", "subject", "body") if k in b}))})
    except M.MailError as exc:
        return _err(exc)


@router.delete("/drafts/{did}")
def delete_draft(did: str) -> JSONResponse:
    try:
        _svc().delete_draft(did)
    except M.MailError as exc:
        return _err(exc)
    return JSONResponse({"ok": True})


@router.post("/drafts/{did}/prepare")
def prepare(did: str) -> JSONResponse:
    try:
        return JSONResponse({"card": _svc().prepare_send(did)})
    except M.MailError as exc:
        return _err(exc)


@router.post("/drafts/{did}/send")
async def send(did: str, request: Request) -> JSONResponse:
    b = await _body(request)
    s = _svc()
    try:
        d = await asyncio.to_thread(s.send, did, str(b.get("fingerprint") or ""), approved_by="human", via="ui")
    except M.MailError as exc:
        return _err(exc)
    return JSONResponse({"draft": asdict(d)})


@router.post("/drafts/{did}/reconcile")
async def reconcile(did: str) -> JSONResponse:
    s = _svc()
    try:
        return JSONResponse({"draft": asdict(await asyncio.to_thread(s.reconcile, did))})
    except M.MailError as exc:
        return _err(exc)


@router.post("/drafts/{did}/reopen")
def reopen(did: str) -> JSONResponse:
    try:
        return JSONResponse({"draft": asdict(_svc().reopen(did))})
    except M.MailError as exc:
        return _err(exc)


@router.get("/audit")
def audit(limit: int = 100) -> JSONResponse:
    return JSONResponse({"log": _svc().audit_log(limit)})
