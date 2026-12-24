"""routes/environments.py — Selector de entorno de Andromeda Code (este ordenador, simuladores iOS/Android, VM y contenedor).

GET  /api/code/environments                 → {"environments": [...], "platform": "darwin|linux|win32"} (?refresh=1 sin caché)
POST /api/code/environments/{id}/start      body {"confirm": true} → arranca (simulador, emulador, VM o contenedor)
POST /api/code/environments/{id}/stop       body {"confirm": true} → apaga
GET  /api/code/environments/{id}/screen     → image/png de la pantalla del simulador (404 si el entorno no tiene)
POST /api/code/environments/{id}/receipt    body {"confirm": true, "action": "exec"|"install", argv | folder+path} → recibo (un uso, 120 s)
POST /api/code/environments/{id}/exec       body {"confirm": true, "receipt", "argv": [...]} → contenedor Linux, emulador Android, simulador iOS
                                            (simctl spawn) y Parallels (prlctl exec). Lo lanza la persona desde la interfaz; no es
                                            una herramienta del agente.
POST /api/code/environments/{id}/open-url   body {"confirm": true, "url"} → abre la URL (o deep link) en el simulador/emulador (UI-B)
GET  /api/code/environments/runs[?limit=&provider=]  → registro de las últimas ejecuciones del broker (sin secretos) (ENV-MLOPS-06)
GET  /api/code/environments/project?folder=<id>  → gestor, venv e intérprete del proyecto + comandos sugeridos (solo lee archivos)
POST /api/code/environments/project/venv    body {"confirm": true, "folder"} → crea `.venv` (sin instalar nada)
POST /api/code/environments/{id}/install    body {"confirm": true, "receipt", "folder", "path"} → instala .app/.apk de una carpeta de Code (UI-B)

Arrancar, apagar y ejecutar tienen efectos: la interfaz pide confirmación y el endpoint exige `confirm: true` (además del
token de sesión que el middleware ya exige a todo POST). El id se busca en la lista detectada; nunca se construye un comando
con un id que no exista.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import secrets
import sys
import threading
import time

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from app.code import environments as envs

router = APIRouter()
MAX_ARGS = 64
MAX_ARG_LEN = 4000


# AME-030: exec/install exigen un RECIBO ligado a (entorno, acción, argv o artefacto), de un solo uso y con caducidad. `confirm: true`
# por sí solo ya no basta: un cliente que repite o altera el cuerpo no puede ejecutar algo distinto de lo que la persona aprobó.
RECEIPT_TTL = 120.0
_MAX_RECEIPTS = 256
_receipts: dict[str, tuple[str, float]] = {}
_receipts_lock = threading.Lock()
RECEIPT_ACTIONS = ("exec", "install")


def _digest(env_id: str, action: str, payload) -> str:
    raw = json.dumps({"env": env_id, "action": action, "payload": payload}, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def issue_receipt(env_id: str, action: str, payload, *, now: float | None = None) -> str:
    t = time.monotonic() if now is None else now
    token = secrets.token_urlsafe(24)
    with _receipts_lock:
        for k in [k for k, (_, exp) in _receipts.items() if exp <= t]:
            _receipts.pop(k, None)
        if len(_receipts) >= _MAX_RECEIPTS:
            _receipts.pop(min(_receipts, key=lambda k: _receipts[k][1]), None)
        _receipts[token] = (_digest(env_id, action, payload), t + RECEIPT_TTL)
    return token


def consume_receipt(token, env_id: str, action: str, payload, *, now: float | None = None) -> bool:
    """True solo si el recibo existe, no caducó, no se usó y corresponde EXACTAMENTE a esta acción. Se gasta siempre."""
    if not isinstance(token, str) or not token:
        return False
    t = time.monotonic() if now is None else now
    with _receipts_lock:
        v = _receipts.pop(token, None)
    if v is None:
        return False
    digest, exp = v
    return exp > t and secrets.compare_digest(digest, _digest(env_id, action, payload))


def _argv_valido(argv) -> bool:
    return (isinstance(argv, list) and bool(argv) and len(argv) <= MAX_ARGS
            and all(isinstance(a, str) and 0 < len(a) <= MAX_ARG_LEN and "\x00" not in a for a in argv))


def _artefacto(app) -> dict:
    """Identidad del artefacto a instalar: ruta resuelta + tamaño y mtime (si cambia tras aprobar, el recibo no vale)."""
    st = app.stat()
    return {"path": str(app), "size": st.st_size, "mtime_ns": st.st_mtime_ns}


def _err(code: str, status: int) -> JSONResponse:
    """`reason` es el código estable (la interfaz elige el texto y la acción); `error_key` el texto genérico traducible."""
    return JSONResponse(status_code=status, content={"error": code, "reason": code, "error_key": "err.env_action"})


async def _body(request: Request) -> dict:
    try:
        b = await request.json()
        return b if isinstance(b, dict) else {}
    except Exception:                                          # noqa: BLE001
        return {}


async def _env_o_error(env_id: str):
    env = await asyncio.to_thread(envs.find, env_id)
    if env is None:
        return None, _err("unknown_environment", 404)
    return env, None


@router.get("")
async def listar(refresh: bool = False) -> JSONResponse:
    if refresh:
        envs.clear_cache()
    lista = await asyncio.to_thread(envs.detect_all)
    return JSONResponse({"environments": [e.public() for e in lista], "platform": sys.platform})


@router.get("/runs")
async def ejecuciones(limit: int = 50, provider: str = "") -> JSONResponse:
    from app.execution.code_env_provider import broker
    return JSONResponse({"runs": broker().history(limit, provider or None), "active": broker().active()})


def _carpeta(folder: str):
    from app.code.folders import FolderError, FolderRegistry
    from app.platform_support import paths as _paths
    try:
        return FolderRegistry(_paths.data_dir()).resolve(folder), None
    except FolderError:
        return None, _err("unknown_folder", 404)


@router.get("/project")
async def proyecto(folder: str = "") -> JSONResponse:
    from app.execution import code_project_env as project_env
    root, err = _carpeta(folder)
    if err:
        return err
    return JSONResponse(await asyncio.to_thread(project_env.detect, root))


@router.post("/project/venv")
async def crear_venv(request: Request) -> JSONResponse:
    from app.execution import code_project_env as project_env
    body = await _body(request)
    if body.get("confirm") is not True:
        return _err("confirm_required", 428)
    root, err = _carpeta(str(body.get("folder") or ""))
    if err:
        return err
    try:
        res = await asyncio.to_thread(project_env.create_venv, root)
    except project_env.ProjectEnvError as e:
        return _err(e.code, 502 if e.code == "venv_failed" else 409)
    return JSONResponse({"ok": True, **res})


async def _accion(request: Request, env_id: str, fn) -> JSONResponse:
    if (await _body(request)).get("confirm") is not True:
        return _err("confirm_required", 428)
    env, err = await _env_o_error(env_id)
    if err:
        return err
    try:
        await asyncio.to_thread(fn, env)
    except envs.EnvError as e:
        return _err(e.code, e.status)
    nuevo = await asyncio.to_thread(envs.find, env_id)
    return JSONResponse({"ok": True, "environment": (nuevo or env).public()})


@router.post("/{env_id}/start")
async def arrancar(env_id: str, request: Request) -> JSONResponse:
    return await _accion(request, env_id, envs.start)


@router.post("/{env_id}/stop")
async def apagar(env_id: str, request: Request) -> JSONResponse:
    return await _accion(request, env_id, envs.stop)


@router.get("/{env_id}/screen")
async def pantalla(env_id: str) -> Response:
    env, err = await _env_o_error(env_id)
    if err:
        return err
    if not env.can_screen:
        return _err("no_screen", 404)
    try:
        png = await asyncio.to_thread(envs.screen, env)
    except envs.EnvError as e:
        return _err(e.code, e.status)
    return Response(content=png, media_type="image/png", headers={"Cache-Control": "no-store"})


@router.post("/{env_id}/exec")
async def ejecutar(env_id: str, request: Request) -> JSONResponse:
    body = await _body(request)
    if body.get("confirm") is not True:
        return _err("confirm_required", 428)
    argv = body.get("argv")
    if not _argv_valido(argv):
        return _err("bad_argv", 422)
    env, err = await _env_o_error(env_id)
    if err:
        return err
    if not env.can_exec:
        return _err("no_exec", 400)
    if not body.get("receipt"):
        return _err("receipt_required", 428)
    if not consume_receipt(body.get("receipt"), env.id, "exec", argv):
        return _err("receipt_invalid", 403)
    try:
        res = await asyncio.to_thread(envs.run_exec, env, argv)
    except envs.EnvError as e:
        return _err(e.code, e.status)
    return JSONResponse(res)


def _resolver_app(body: dict):
    from app.code.folders import FolderError, FolderRegistry
    from app.platform_support import paths as _paths
    from app.core.workspace import WorkspaceError, _resolve_inside
    try:
        root = FolderRegistry(_paths.data_dir()).resolve(str(body.get("folder") or ""))
        return _resolve_inside(root, str(body.get("path") or ""))
    except (FolderError, WorkspaceError):
        return None


@router.post("/{env_id}/receipt")
async def recibo(env_id: str, request: Request) -> JSONResponse:
    """Emite el recibo de UNA acción concreta (body: confirm, action, y argv | folder+path). Lo gasta exec/install."""
    body = await _body(request)
    if body.get("confirm") is not True:
        return _err("confirm_required", 428)
    action = body.get("action")
    if action not in RECEIPT_ACTIONS:
        return _err("bad_action", 422)
    env, err = await _env_o_error(env_id)
    if err:
        return err
    if action == "exec":
        argv = body.get("argv")
        if not _argv_valido(argv):
            return _err("bad_argv", 422)
        if not env.can_exec:
            return _err("no_exec", 400)
        payload = argv
    else:
        if not env.can_install:
            return _err("no_install", 400)
        app = _resolver_app(body)
        if app is None or not app.exists():
            return _err("bad_app", 422)
        payload = _artefacto(app)
    return JSONResponse({"receipt": issue_receipt(env.id, action, payload), "action": action, "expires_in": int(RECEIPT_TTL),
                         "single_use": True, "bound_to": payload})


@router.post("/{env_id}/open-url")
async def abrir_url(env_id: str, request: Request) -> JSONResponse:
    body = await _body(request)
    if body.get("confirm") is not True:
        return _err("confirm_required", 428)
    env, err = await _env_o_error(env_id)
    if err:
        return err
    if not env.can_open_url:
        return _err("no_open_url", 400)
    try:
        await asyncio.to_thread(envs.open_url, env, str(body.get("url") or ""))
    except envs.EnvError as e:
        return _err(e.code, e.status)
    return JSONResponse({"ok": True})


@router.post("/{env_id}/install")
async def instalar_app(env_id: str, request: Request) -> JSONResponse:
    """La app tiene que estar DENTRO de una carpeta de Code registrada (nunca una ruta libre del disco)."""
    body = await _body(request)
    if body.get("confirm") is not True:
        return _err("confirm_required", 428)
    env, err = await _env_o_error(env_id)
    if err:
        return err
    if not env.can_install:
        return _err("no_install", 400)
    app = _resolver_app(body)
    if app is None:
        return _err("bad_app", 422)
    if not body.get("receipt"):
        return _err("receipt_required", 428)
    try:
        artefacto = _artefacto(app)
    except OSError:
        return _err("bad_app", 422)
    if not consume_receipt(body.get("receipt"), env.id, "install", artefacto):
        return _err("receipt_invalid", 403)
    try:
        await asyncio.to_thread(envs.install_app, env, app)
    except envs.EnvError as e:
        return _err(e.code, e.status)
    return JSONResponse({"ok": True})
