"""
Copias de seguridad y migración entre equipos (F76, §4.13).

  POST /api/backup/export   → crea un .zip con TODO lo exportable (conversaciones, memorias con fecha e importancia, perfil,
                              ajustes sin claves, skills y proyectos) + manifiesto con sha256, y lo guarda en data/backups/.
  GET  /api/backup/list     → copias que hay en esta carpeta.
  POST /api/backup/inspect  → (multipart `file`) o {"name": "<copia ya guardada>"}: verifica hashes y devuelve la VISTA PREVIA
                              de qué se importaría. No escribe datos.
  POST /api/backup/restore  → {"name": ..., "profile": false, "settings": false}: fusiona (nunca borra) tras guardar una
                              copia de seguridad de tu estado actual.
  POST /api/backup/import   → compatibilidad con el JSON de la versión 1.1 (ahora restaura también conversaciones y conserva
                              fecha e importancia, sin duplicar).
"""
from __future__ import annotations

import re

from fastapi import APIRouter, HTTPException, Request
from starlette.datastructures import UploadFile
from fastapi.responses import JSONResponse

from app.data import backup as bk

router = APIRouter(prefix="/api/backup", tags=["Backup"])
_NOMBRE = re.compile(r"^andromeda-[\w-]+(\.[\w-]+)*\.zip(\.enc)?$")      # CORE-09: también las cifradas (.zip.enc)
from app.security.body_limits import BACKUP_UPLOAD as MAX_UPLOAD     # SEC-05: mismo valor que el límite de la ruta (G-028)


def _resolver(request: Request, name: str):
    if not name or not _NOMBRE.match(name):
        raise HTTPException(400, "nombre de copia no válido")
    p = bk.backups_dir(request.app) / name
    if not p.is_file():
        raise HTTPException(404, "esa copia no existe en esta carpeta")
    return p


@router.post("/export")
async def export_backup(request: Request) -> JSONResponse:
    try:
        try:
            body = await request.json()
        except Exception:                                      # noqa: BLE001 — sin cuerpo: copia sin cifrar
            body = {}
        body = body if isinstance(body, dict) else {}
        # SEC-08 paso 5: con una cuenta local iniciada, exportar todo pide su contraseña (reautenticación). Sin cuenta
        # (Lite normal) no cambia nada.
        from app.routes import auth as _auth
        if _auth.current_user(request) is not None and not await _auth.reauth_ok(request, body.get("current_password") or ""):
            return JSONResponse(status_code=401, content={"error_key": "err.reauth_required", "reauth": True})
        res = await bk.build(request.app, password=body.get("password") or None)
    except bk.BackupError as exc:
        raise HTTPException(400, str(exc)) from exc
    return JSONResponse(content={"success": True, **res, "conversations": res["counts"].get("conversaciones", 0),
                                 "memories": res["counts"].get("memorias", 0)})


@router.get("/list")
async def list_backups(request: Request) -> JSONResponse:
    return JSONResponse(content={"backups": bk.list_backups(request.app), "dir": str(bk.backups_dir(request.app))})


@router.post("/inspect")
async def inspect_backup(request: Request) -> JSONResponse:
    ctype = request.headers.get("content-type", "")
    try:
        if ctype.startswith("multipart/form-data"):
            form = await request.form()
            up = form.get("file")
            if not isinstance(up, UploadFile):
                raise HTTPException(400, "falta el archivo")
            try:
                ruta = await bk.copy_stream_into_backups(request.app, up, limite=MAX_UPLOAD)     # a disco por trozos, nunca entero en memoria
            except bk.BackupTooLarge as exc:
                raise HTTPException(413, "el archivo es demasiado grande") from exc
            password = form.get("password") if isinstance(form.get("password"), str) else None
        else:
            body = await request.json()
            ruta = _resolver(request, str(body.get("name") or ""))
            password = body.get("password") or None
        rep = await bk.inspect(request.app, ruta, password=password)
    except bk.BackupError as exc:
        return JSONResponse(status_code=422, content={"ok": False, "error": str(exc)})
    return JSONResponse(content={**rep, "name": ruta.name})


@router.post("/restore")
async def restore_backup(request: Request) -> JSONResponse:
    body = await request.json()
    ruta = _resolver(request, str(body.get("name") or ""))
    if getattr(request.app.state, "read_only_reason", None):
        raise HTTPException(503, "la app está en modo solo lectura; no se puede restaurar ahora")
    try:
        res = await bk.restore(request.app, ruta, profile=bool(body.get("profile")), settings=bool(body.get("settings")),
                               password=body.get("password") or None)
    except bk.BackupError as exc:
        return JSONResponse(status_code=422, content={"ok": False, "error": str(exc)})
    return JSONResponse(content={"ok": True, **res})


# AME-025: esquema con límites del JSON heredado (1.1). Todo se valida ANTES de escribir; un solo elemento inválido = 422 y cero escrituras.
MAX_IMPORT_MEMORIES = 5000
MAX_IMPORT_CONVERSATIONS = 2000
MAX_IMPORT_FACT_CHARS = 4000
MAX_IMPORT_MESSAGES = 5000
IMPORT_ORIGIN = "imported"        # fijo: el payload NO decide el origen (antes `origin: "user"` daba autoridad de usuario a lo importado)


class _ImportInvalido(ValueError):
    pass


def _texto(v, maximo: int, campo: str, *, obligatorio: bool = False) -> str | None:
    if v is None:
        if obligatorio:
            raise _ImportInvalido(campo)
        return None
    if not isinstance(v, str) or len(v) > maximo or "\x00" in v:
        raise _ImportInvalido(campo)
    return v


def _validar_import(body) -> tuple[list[dict], list[dict]]:
    if not isinstance(body, dict):
        raise _ImportInvalido("cuerpo")
    memorias: list[dict] = []
    if body.get("memories") is not None:
        if not isinstance(body["memories"], list) or len(body["memories"]) > MAX_IMPORT_MEMORIES:
            raise _ImportInvalido("memories")
        for m in body["memories"]:
            if not isinstance(m, dict):
                raise _ImportInvalido("memories[]")
            if not m.get("content"):
                continue                                     # como antes: sin contenido se ignora
            import math
            contenido = _texto(m.get("content"), MAX_IMPORT_FACT_CHARS, "content", obligatorio=True)
            imp = m.get("importance")
            if imp is None:
                imp = 0.5
            if isinstance(imp, bool) or not isinstance(imp, (int, float)) or not math.isfinite(imp) or not 0.0 <= float(imp) <= 1.0:
                raise _ImportInvalido("importance")
            memorias.append({"content": contenido, "source": _texto(m.get("source"), 64, "source") or "import",
                             "category": _texto(m.get("category"), 64, "category") or "general", "importance": float(imp),
                             "created_at": _texto(m.get("created_at"), 64, "created_at")})
    conversaciones: list[dict] = []
    if body.get("conversations") is not None:
        if not isinstance(body["conversations"], list) or len(body["conversations"]) > MAX_IMPORT_CONVERSATIONS:
            raise _ImportInvalido("conversations")
        for c in body["conversations"]:
            if not isinstance(c, dict):
                raise _ImportInvalido("conversations[]")
            if not c.get("id"):
                continue
            _texto(c.get("id"), 128, "id", obligatorio=True)
            msgs = c.get("messages")
            if msgs is not None and not (isinstance(msgs, list) and len(msgs) <= MAX_IMPORT_MESSAGES and all(isinstance(x, dict) for x in msgs)):
                raise _ImportInvalido("messages")
            conversaciones.append(c)
    return memorias, conversaciones


@router.post("/import")
async def import_backup(request: Request, dry_run: bool = False) -> JSONResponse:
    """JSON de la 1.1 (`{"memories": [...], "conversations": [...]}`).

    AME-025: valida todo primero (422 sin escribir nada), respeta el modo solo lectura (503), marca lo importado con origen fijo
    `imported` e ignora el `origin` del payload, y es idempotente (lo ya existente se omite). `dry_run` (query o cuerpo) cuenta
    qué se importaría sin tocar nada."""
    try:
        body = await request.json()
    except Exception:                                          # noqa: BLE001
        return JSONResponse(status_code=422, content={"ok": False, "error_key": "err.invalid_request"})
    try:
        memorias, conversaciones = _validar_import(body)
    except _ImportInvalido as exc:
        return JSONResponse(status_code=422, content={"ok": False, "error": f"formato no válido ({exc}); no se ha importado nada"})
    dry = dry_run or body.get("dry_run") is True
    if not dry and getattr(request.app.state, "read_only_reason", None):
        raise HTTPException(503, "la app está en modo solo lectura; no se puede importar ahora")
    mem = getattr(request.app.state, "memory_store", None)
    chats = getattr(request.app.state, "chat_store", None)
    añadidas = omitidas = 0
    if mem is not None and memorias:
        vistos = {bk._norm(m["content"]) for m in await mem.list_all(limit=1_000_000, include_superseded=True)}
        for m in memorias:
            k = bk._norm(m["content"])
            if k in vistos:
                omitidas += 1
                continue
            vistos.add(k)
            if dry:
                añadidas += 1
            elif await mem.add_fact(m["content"], source=m["source"], category=m["category"], importance=m["importance"],
                                    origin=IMPORT_ORIGIN, created_at=m["created_at"], decide=False, by="importación"):
                añadidas += 1
    convs = 0
    if chats is not None and conversaciones:
        existentes = {c.get("id") for c in chats.list_conversations()}
        for c in conversaciones:
            if c["id"] in existentes:
                continue
            existentes.add(c["id"])
            if dry or chats.upsert_conversation(c):
                convs += 1
    return JSONResponse(content={"success": True, "dry_run": dry, "memories_imported": añadidas, "memories_skipped": omitidas,
                                 "conversations_imported": convs})
