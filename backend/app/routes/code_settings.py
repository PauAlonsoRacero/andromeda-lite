"""routes/code_settings.py — ajustes por capas y memoria de una carpeta de Andromeda Code.

GET    /api/code/folders/{fid}/settings            valor efectivo, de qué capa sale, lo ignorado y lo pendiente de aprobar
POST   /api/code/folders/{fid}/settings/approve    body {file, sha256, confirm:true} → aprueba lo que ese archivo amplía
POST   /api/code/folders/{fid}/trust               body {trusted: bool} → sus instrucciones, agentes, ganchos y ajustes se aplican (o dejan de aplicarse)
GET    /api/code/folders/{fid}/memory              archivos que Andromeda recuerda de esta carpeta
DELETE /api/code/folders/{fid}/memory              body {path, confirm:true} → olvida uno
GET    /api/code/folders/{fid}/agents              agentes disponibles en la carpeta, de dónde salen y cuáles esperan tu visto bueno
POST   /api/code/folders/{fid}/agents/{name}/approve   body {sha256, confirm:true}
GET    /api/code/agent-settings                    modelo de cada papel, visto bueno a cambios grandes y comprobación de páginas
PUT    /api/code/agent-settings                    body {models?: {plan|review|execute|explore: modelo|""}, plan_gate?: bool, check_pages?: bool}
GET    /api/code/page-shots/{id}                   captura de una página comprobada
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse

from app.platform_support import paths
from app.agent import settings_layers as layers
from app.routes.code import _root
from app.routes.code_threads import _body

router = APIRouter(prefix="/api/code", tags=["Code"])


def _trust():
    from app.security.workspace_trust import TrustStore
    return TrustStore(paths.data_dir() / "trust.json")


def _trusted(root) -> bool:
    return _trust().is_trusted(root)


def confirmed(root, body: dict) -> None:
    """Aprobar algo del proyecto exige carpeta de confianza, la huella que se enseñó y confirmación."""
    if not _trusted(root):
        raise HTTPException(403, {"error_key": "err.folder_untrusted"})
    if body.get("confirm") is not True or not isinstance(body.get("sha256"), str):
        raise HTTPException(409, {"error_key": "err.confirm_required"})


@router.get("/folders/{fid}/settings")
def settings(fid: str) -> JSONResponse:
    root = _root(fid)
    return JSONResponse(layers.resolve(root, paths.data_dir(), trusted=_trusted(root)))


@router.post("/folders/{fid}/settings/approve")
async def approve(fid: str, request: Request) -> JSONResponse:
    root, body = _root(fid), await _body(request)
    confirmed(root, body)
    try:
        return JSONResponse({"approved": layers.approve(paths.data_dir(), root, str(body.get("file") or ""), body["sha256"])})
    except FileNotFoundError as exc:
        raise HTTPException(404, "archivo no encontrado") from exc
    except ValueError as exc:
        raise HTTPException(409, {"error_key": "err.hash_changed"}) from exc


@router.post("/folders/{fid}/trust")
async def trust(fid: str, request: Request) -> JSONResponse:
    """Confiar en una carpeta no concede permisos: solo deja que lo que trae escrito el proyecto llegue al agente."""
    root, body = _root(fid), await _body(request)
    if not isinstance(body.get("trusted"), bool):
        raise HTTPException(422, "trusted debe ser true o false")
    (_trust().trust if body["trusted"] else _trust().revoke)(root)
    return JSONResponse({"trusted": _trusted(root)})


@router.get("/folders/{fid}/memory")
def memory(fid: str) -> JSONResponse:
    from app.memory import files as mf
    _root(fid)
    root = mf.root_for_folder(paths.data_dir(), fid)
    return JSONResponse({"files": [{"path": p.relative_to(root).as_posix(), "text": p.read_text(encoding="utf-8")[:mf.MAX_BYTES]}
                                   for p in mf._files(root) if p.name != "INDEX.md"]})


@router.delete("/folders/{fid}/memory")
async def forget(fid: str, request: Request) -> JSONResponse:
    from app.memory import files as mf
    _root(fid)
    body = await _body(request)
    if body.get("confirm") is not True:
        raise HTTPException(409, {"error_key": "err.confirm_required"})
    root = mf.root_for_folder(paths.data_dir(), fid)
    try:
        dest = mf._resolve(root, str(body.get("path") or ""))
    except mf.MemoryFileError as exc:
        raise HTTPException(400, "ruta no válida") from exc
    if not dest.is_file():
        raise HTTPException(404, "archivo no encontrado")
    dest.unlink()
    (root / "INDEX.md").unlink(missing_ok=True)
    return JSONResponse({"ok": True})


@router.get("/folders/{fid}/agents")
def agents(fid: str) -> JSONResponse:
    from app.harness import subagent_files as sf
    from app.harness import subagents as sa
    root = _root(fid)
    trusted = _trusted(root)
    builtin = {n: s for n, s in sa.load().items() if n != "lector"}
    found = sf.discover(root, paths.data_dir(), trusted=trusted, builtin=builtin)
    rows = [{**sf.describe(s), "state": "active"} for s in [*builtin.values(), *found["profiles"].values()]]
    rows += [{**p, "source": "project", "state": "pending"} for p in found["pending"]]
    return JSONResponse({"trusted": trusted, "agents": rows, "errors": found["errors"], "skipped_untrusted": found["skipped_untrusted"]})


@router.post("/folders/{fid}/agents/{name}/approve")
async def approve_agent(fid: str, name: str, request: Request) -> JSONResponse:
    from app.harness import project_agents as pa
    root, body = _root(fid), await _body(request)
    confirmed(root, body)
    try:
        return JSONResponse({"approved": pa.approve(paths.data_dir(), root, name[:48], body["sha256"])})
    except FileNotFoundError as exc:
        raise HTTPException(404, "agente no encontrado") from exc
    except ValueError as exc:
        raise HTTPException(409, {"error_key": "err.hash_changed"}) from exc


def _data():
    from app.data.thread_data import data_for
    return data_for(paths.data_dir())


def _installed(request: Request) -> list[str] | None:
    reg = getattr(request.app.state, "registry", None)
    return list(reg.available_models) if reg is not None else None


@router.get("/agent-settings")
def agent_settings(request: Request) -> JSONResponse:
    from app.control_plane import agent_settings as ags
    from app.execution.page_check import find_browser
    from app.providers.single_model import is_embedding
    return JSONResponse({**ags.load(_data()), "available": [m for m in _installed(request) or [] if not is_embedding(m)], "browser": find_browser() is not None})


@router.put("/agent-settings")
async def put_agent_settings(request: Request) -> JSONResponse:
    from app.control_plane import agent_settings as ags
    try:
        return JSONResponse(ags.save(_data(), await _body(request), _installed(request)))
    except ValueError as exc:
        raise HTTPException(422, f"valor no válido: {exc}") from exc


@router.get("/page-shots/{sid}")
def page_shot(sid: str) -> FileResponse:
    from app.harness.page_gate import SHOT_ID, shots_dir
    f = shots_dir(paths.data_dir()) / f"{sid}.jpg"
    if not SHOT_ID.match(sid) or not f.is_file():
        raise HTTPException(404, "captura no encontrada")
    return FileResponse(f, media_type="image/jpeg")
