"""routes/ad4_install.py — IN-01..IN-04: API de la transacción de instalación (`core/install_tx`).

POST   /api/install/plan                       {components, scope, project_root?} → plan SIN efectos (JSON + texto)
GET    /api/install/plan/{id}                  el plan guardado (sin contenidos)
POST   /api/install/plan/{id}/approve          {fingerprint, nonce, confirm:true, dangerous:[…]} — SOLO la persona; `nonce` = código de un solo uso del plan (S-02)
POST   /api/install/plan/{id}/apply            aplica lo aprobado (atómico; ante fallo restaura)
POST   /api/install/plan/{id}/rollback         {force?} deshace byte a byte
GET    /api/install/installs                   instalaciones vigentes (manifiestos)
POST   /api/install/installs/{iid}/uninstall   {dry_run=true, keep_data, project, confirm_modified, confirm}
POST   /api/install/prune  ·  GET /api/install/doctor  ·  GET /api/install/quarantine  ·  DELETE /api/install/quarantine/{id}

Aprobar, aplicar, revertir, desinstalar y descartar la cuarentena NO son herramientas del agente: rechazan las llamadas internas del backend
(`x-andromeda-internal`) y exigen `confirm: true`. Los contenidos llegan solo por `content_b64` (nunca `src_path`: sería leer archivos
locales a petición de quien llama). Las listas de confianza (`builtin_ids`, `verified`) las pone el servidor, nunca el cuerpo de la petición.
"""
from __future__ import annotations

import os

from fastapi import APIRouter, Body, Request
from fastapi.responses import JSONResponse

from app.core import install_env as ienv
from app.platform_support import paths
from app.data import install_manifest as im
from app.installation import quarantine as iq
from app.installation import transactions as tx

router = APIRouter(prefix="/api/install", tags=["install"])
_HUMAN = "human:ui"


def _err(msg: str, code: int = 409) -> JSONResponse:
    return JSONResponse(status_code=code, content={"error": msg})


def _human_only(request: Request, body: dict | None) -> JSONResponse | None:
    if request.headers.get("x-andromeda-internal"):
        return JSONResponse(status_code=403, content={"error_key": "err.files_policy", "error": "solo una persona puede hacer esto"})
    if not isinstance(body, dict) or body.get("confirm") is not True:
        return JSONResponse(status_code=400, content={"error_key": "err.confirm_required", "error": "explicit confirmation required"})
    return None


def _trust_env(request: Request) -> dict:
    st = getattr(request.app.state, "install_trust", None) or {}
    return {"builtin_ids": list(st.get("builtin_ids") or []), "verified": dict(st.get("verified") or {})}


@router.post("/plan")
async def make_plan(request: Request, body: dict = Body(...)) -> JSONResponse:
    comps = body.get("components")
    if not isinstance(comps, list):
        return _err("components debe ser una lista", 400)
    for c in comps:
        for f in (c.get("files") or []) if isinstance(c, dict) else []:
            if isinstance(f, dict) and "src_path" in f:
                return _err("src_path no se admite por la API: envía content_b64", 400)
    env = {**_trust_env(request), "requested_by": "ui" if not request.headers.get("x-andromeda-internal") else "agent"}
    if body.get("project_root"):
        env["project_root"] = str(body["project_root"])
    scope = str(body.get("scope") or "user")
    info = ienv.install_env()                                        # GP-02: para qué entorno se instala (Windows/WSL/macOS/Linux)
    if scope == "user":                                              # la raíz de usuario es la del ENTORNO detectado; project/local no la usan
        pe = ienv.plan_env(info)
        if os.environ.get(paths.ENV_VAR):                            # una carpeta de datos fijada a mano manda sobre la estándar del sistema
            pe["scope_root"] = str(paths.data_dir())
        env["scope_root"], env["install_env"] = pe["scope_root"], pe["install_env"]
    try:
        return JSONResponse(ienv.annotate_plan(tx.plan(comps, scope, env), info))
    except tx.InstallError as e:
        return _err(str(e), 400)


@router.get("/plan/{plan_id}")
async def get_plan(plan_id: str) -> JSONResponse:
    try:
        return JSONResponse(tx.get_plan(plan_id))
    except tx.InstallError as e:
        return _err(str(e), 404)


@router.post("/plan/{plan_id}/approve")
async def approve(plan_id: str, request: Request, body: dict = Body(...)) -> JSONResponse:
    bad = _human_only(request, body)
    if bad:
        return bad
    try:
        return JSONResponse(tx.approve(plan_id, str(body.get("fingerprint") or ""), _HUMAN, nonce=str(body.get("nonce") or ""),
                                       dangerous=list(body.get("dangerous") or [])))
    except tx.InstallError as e:
        return _err(str(e))


@router.post("/plan/{plan_id}/apply")
async def apply(plan_id: str, request: Request, body: dict = Body(default={"confirm": True})) -> JSONResponse:
    bad = _human_only(request, body)
    if bad:
        return bad
    try:
        r = tx.apply(plan_id)
    except tx.InstallError as e:
        return _err(str(e))
    return JSONResponse(r, status_code=200 if r.get("ok") else 500)


@router.post("/plan/{plan_id}/rollback")
async def rollback(plan_id: str, request: Request, body: dict = Body(...)) -> JSONResponse:
    bad = _human_only(request, body)
    if bad:
        return bad
    try:
        return JSONResponse(tx.rollback(plan_id, force=bool(body.get("force"))))
    except tx.InstallError as e:
        return _err(str(e))


@router.get("/installs")
async def installs() -> JSONResponse:
    return JSONResponse({"installs": [im.public(m) for m in im.list_manifests(im.get_state_dir())]})


@router.post("/installs/{iid}/uninstall")
async def uninstall(iid: str, request: Request, body: dict = Body(default={})) -> JSONResponse:
    dry = body.get("dry_run", True) is not False
    if not dry:
        bad = _human_only(request, body)
        if bad:
            return bad
    try:
        return JSONResponse(tx.uninstall(iid, dry_run=dry, keep_data=bool(body.get("keep_data")), project=body.get("project") or None,
                                         confirm_modified=bool(body.get("confirm_modified"))))
    except tx.InstallError as e:
        return _err(str(e))


@router.post("/prune")
async def prune(request: Request, body: dict = Body(default={})) -> JSONResponse:
    dry = body.get("dry_run", True) is not False
    if not dry:
        bad = _human_only(request, body)
        if bad:
            return bad
    return JSONResponse(tx.prune(dry_run=dry))


@router.get("/doctor")
async def doctor() -> JSONResponse:
    return JSONResponse(tx.doctor())


@router.get("/quarantine")
async def quarantine_list() -> JSONResponse:
    return JSONResponse({"items": iq.list_quarantine(im.get_state_dir())})


@router.delete("/quarantine/{qid}")
async def quarantine_discard(qid: str, request: Request) -> JSONResponse:
    if request.headers.get("x-andromeda-internal"):
        return JSONResponse(status_code=403, content={"error_key": "err.files_policy"})
    try:
        return JSONResponse({"discarded": iq.discard(im.get_state_dir(), qid)})
    except ValueError as e:
        return _err(str(e), 400)
