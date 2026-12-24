"""routes/projects.py — Archivos y carpetas de cada proyecto."""
from __future__ import annotations

from app.platform_support import paths as _paths
import asyncio
import base64
import logging
import difflib
import hashlib

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, JSONResponse

from app.memory import projects as pj

logger = logging.getLogger("andromeda.routes.projects")
router = APIRouter(prefix="/api/projects", tags=["Projects"])


def _err(exc: Exception, code: int = 400) -> JSONResponse:
    return JSONResponse(status_code=code, content={"error_key": "err.project_file",
                                                   "message": str(exc)})


@router.get("/{project_id}/memory")
async def get_memory(project_id: str) -> JSONResponse:
    from app.memory import project_memory as pm
    try:
        texto, rev = pm.read_versioned(project_id)                       # PMN-007: `rev` es aditivo (clientes antiguos lo ignoran)
        return JSONResponse({"memory": texto, "rev": rev})
    except pj.ProjectError as exc:
        return _err(exc)


@router.put("/{project_id}/memory")
async def put_memory(project_id: str, request: Request) -> JSONResponse:
    from app.memory import project_memory as pm
    body = await request.json()
    try:
        # PMN-007: `rev` opcional en el cuerpo = revisión leída (CAS → 409 si cambió); la respuesta añade rev/truncated/excess
        r = pm.write_checked(project_id, str((body or {}).get("memory") or ""), expected_rev=(body or {}).get("rev"))
        return JSONResponse({"memory": r["text"], "rev": r["rev"], "truncated": r["truncated"], "excess": r["excess"]})
    except pm.ConflictError as exc:
        return JSONResponse(status_code=409, content={"error_key": "err.conflict", "message": str(exc)})
    except pj.ProjectError as exc:
        return _err(exc)


@router.get("/{project_id}/files")
async def list_files(project_id: str) -> JSONResponse:
    try:
        return JSONResponse({"files": pj.list_files(project_id)})
    except pj.ProjectError as exc:
        return _err(exc)


def _rules_review(project_id: str, path: str, data: bytes) -> dict:
    target = pj._inside(pj.project_root(project_id), path)
    if target.name.upper() != "AGENTS.MD":
        raise pj.ProjectError("AGENTS.md")
    if len(data) > 65536 or (target.exists() and target.stat().st_size > 65536):
        raise pj.ProjectError("AGENTS.md > 64 KiB")
    old = target.read_bytes() if target.exists() else b""
    before, after = old.decode("utf-8"), data.decode("utf-8")
    fingerprint = hashlib.sha256(b"".join(hashlib.sha256(part).digest() for part in
                                        (project_id.encode(), path.encode(), old, data))).hexdigest()
    diff = difflib.unified_diff(before.splitlines(), after.splitlines(), fromfile=path, tofile=path, lineterm="")
    return {"fingerprint": fingerprint, "diff": "\n".join(diff), "same": old == data}


@router.post("/{project_id}/rules-preview")
async def rules_preview(project_id: str, request: Request) -> JSONResponse:
    body = await request.json()
    try:
        return JSONResponse(_rules_review(project_id, body["path"], base64.b64decode(body["content_b64"], validate=True)))
    except (pj.ProjectError, ValueError, OSError, TypeError, KeyError) as exc:
        return _err(exc)


@router.post("/{project_id}/files")
async def upload(project_id: str, request: Request) -> JSONResponse:
    """Sube uno o varios archivos: {"files": [{"path": "carpeta/a.py", "content_b64": "…"}]}.

    La interfaz manda las rutas relativas de una carpeta completa, así que la
    estructura de subcarpetas se conserva.
    """
    body = await request.json()
    guardados, errores = [], []
    for f in (body.get("files") if isinstance(body.get("files"), list) else [])[:500]:
        try:
            datos = base64.b64decode(f.get("content_b64") or "", validate=False)
            path = f.get("path") or ""
            if pj._inside(pj.project_root(project_id), path).name.upper() == "AGENTS.MD":
                review = _rules_review(project_id, path, datos)
                if review["same"]:
                    continue
                if f.get("approved_rules") != review["fingerprint"]:
                    raise pj.ProjectError("AGENTS.md · approval required")
            guardados.append(pj.save_file(project_id, f.get("path") or "", datos))
        except (pj.ProjectError, ValueError, OSError) as exc:
            errores.append({"path": f.get("path"), "error": str(exc)})
    return JSONResponse({"saved": guardados, "errors": errores,
                         "files": pj.list_files(project_id) if guardados else None})


@router.delete("/{project_id}/files")
async def delete(project_id: str, path: str) -> JSONResponse:
    try:
        return JSONResponse({"deleted": pj.delete_path(project_id, path),
                             "files": pj.list_files(project_id)})
    except pj.ProjectError as exc:
        return _err(exc)


@router.get("/{project_id}/files/raw")
async def raw(project_id: str, path: str):
    try:
        destino = pj._inside(pj.project_root(project_id), path)
    except pj.ProjectError as exc:
        return _err(exc)
    if not destino.is_file():
        return JSONResponse(status_code=404, content={"error_key": "err.not_found"})
    # SA2-08: servía HTML/SVG con el ORIGEN de la API y sin CSP (lo que /api/files/raw ya evitaba, F22): un .html escrito por el
    # modelo ejecutaba scripts con acceso a la API al abrir el enlace. Es la ruta de DESCARGA: adjunto + sandbox sin scripts.
    from app.core.preview_csp import headers as _hdr
    from app.routes.files import _content_disposition
    return FileResponse(str(destino), headers={**_hdr(destino.suffix), "Content-Disposition": _content_disposition(destino.name)})


@router.get("/{project_id}/view/{path:path}")
async def view(project_id: str, path: str, scripts: int = 0):
    """Vista previa de un archivo del proyecto (igual que /api/files/view)."""
    from pathlib import Path as _P
    from fastapi.responses import HTMLResponse
    from app.core.doc_preview import CONVERTIBLES
    from app.core.preview_csp import headers as _hdr
    try:
        destino = pj._inside(pj.project_root(project_id), path)
    except pj.ProjectError as exc:
        return _err(exc)
    if not destino.is_file():
        return JSONResponse(status_code=404, content={"error_key": "err.not_found"})
    conv = CONVERTIBLES.get(_P(destino).suffix.lower())
    if conv:
        try:
            return HTMLResponse(conv(destino), headers=_hdr(".html", converted=True))
        except Exception as exc:                          # noqa: BLE001
            logger.warning(f"No se pudo convertir {path}: {exc}")
            return JSONResponse(status_code=422, content={"error_key": "err.preview_failed"})
    from app.core.preview_inline import inline_page
    raiz = pj.project_root(project_id)
    pagina = await asyncio.to_thread(inline_page, path, destino, lambda r: pj._inside(raiz, r), bool(scripts))
    if pagina is not None:
        return HTMLResponse(pagina, headers=_hdr(".html", scripts=bool(scripts)))
    return FileResponse(str(destino), headers=_hdr(_P(destino).suffix, scripts=bool(scripts)))


@router.get("/{project_id}/runs")
async def project_runs(project_id: str, request: Request) -> JSONResponse:
    """Vista «Proyecto» (11.6): una fila por chat con su estado, calculada de los eventos de cada chat POR SEPARADO. Solo lectura."""
    import os
    from pathlib import Path

    from app.agent.project_runs import project_runs as build
    from app.eventlog import get_eventlog
    if len(project_id) > 128:
        return JSONResponse(status_code=422, content={"error": "id de proyecto demasiado largo"})
    store = getattr(request.app.state, "chat_store", None)
    convs = store.list_conversations() if store is not None else []
    log = get_eventlog(_paths.data_dir())
    jm = getattr(request.app.state, "agent_jobs", None)
    live: dict[str, str] = {}
    for j in getattr(jm, "_jobs", {}).values():
        cid = j.meta.get("conv")
        if cid and not j.meta.get("incognito") and j.status in ("running", "waiting_approval"):
            live[cid] = "waiting_approval" if (live.get(cid) == "waiting_approval" or j.status == "waiting_approval") else "running"
    return JSONResponse(build(project_id, convs, lambda cid: log.events(cid, limit=5000), lambda cid: live.get(cid)))


# ── P62: metadatos canónicos del proyecto ────────────────────────────────────
@router.get("")
async def list_projects() -> JSONResponse:
    from app.memory import project_store as ps
    out = []
    for p in ps.list_all():
        try:
            p = {**p, "agents_md_tokens": pj.agents_md(p["id"])["tokens"]}      # P3: coste visible en la interfaz
        except Exception:                                                     # noqa: BLE001
            p = {**p, "agents_md_tokens": 0}
        out.append(p)
    return JSONResponse({"projects": out})


@router.post("")
async def create_project(request: Request) -> JSONResponse:
    from app.memory import project_store as ps
    try:
        return JSONResponse(ps.create(await request.json()))
    except ps.ConflictError as exc:
        return JSONResponse(status_code=409, content={"error_key": "err.conflict", "current": exc.current})
    except pj.ProjectError as exc:
        return _err(exc)


@router.post("/{project_id}/context-preview")
async def context_preview(project_id: str, request: Request) -> JSONResponse:
    """PMN-009: «Qué recibirá la próxima tarea». SOLO LECTURA: secciones con procedencia, recortes, exclusiones, tokens, conflictos y
    si una ejecución viva (snapshot_hash) usa un contexto viejo. No devuelve memoria ni prompts internos."""
    from app.harness import instruction_context as ic
    try:
        body = await request.json()
    except ValueError:
        body = {}
    try:
        if isinstance(body, dict) and body.get("estimate_window") and not body.get("num_ctx"):
            from app.providers.inference_tuning import current_hardware, options_from_hardware
            body["num_ctx"] = options_from_hardware({}, current_hardware()).get("num_ctx")
        return JSONResponse(ic.api_preview(project_id, body, _paths.data_dir()))
    except pj.ProjectError as exc:
        return JSONResponse(status_code=404, content={"error_key": "err.not_found"}) if str(exc) == "no existe" else _err(exc)


@router.post("/{project_id}/instructions/analyze")
async def analyze_instructions(project_id: str, request: Request) -> JSONResponse:
    """PMN-009: editor de instrucciones con revisión y diff. NO guarda: compara con lo guardado, avisa de conflicto de revisión
    (`conflict`) y analiza el contrato. Para guardar se usa PUT /api/projects/{id} con la revisión vista (409 si es vieja)."""
    from app.harness import instruction_context as ic
    try:
        body = await request.json()
    except ValueError:
        body = {}
    body = body if isinstance(body, dict) else {}
    try:
        return JSONResponse(ic.analyze_edit(project_id, str(body.get("instructions") or ""), int(body.get("revision") or 0)))
    except pj.ProjectError as exc:
        return JSONResponse(status_code=404, content={"error_key": "err.not_found"}) if str(exc) == "no existe" else _err(exc)
    except ValueError as exc:
        return _err(exc)


@router.post("/import")
async def import_projects(request: Request) -> JSONResponse:
    """Importación explícita e idempotente desde localStorage; informa conflictos sin sobrescribir."""
    from app.memory import project_store as ps
    body = await request.json()
    try:
        return JSONResponse(ps.import_from_browser(body.get("projects") if isinstance(body, dict) else body))
    except pj.ProjectError as exc:
        return _err(exc)


@router.get("/{project_id}")
async def get_project(project_id: str) -> JSONResponse:
    from app.memory import project_store as ps
    try:
        p = ps.get(project_id) if pj._ID_OK.match(project_id) else None
    except pj.ProjectError:
        p = None
    return JSONResponse(p) if p else JSONResponse(status_code=404, content={"error_key": "err.not_found"})


@router.put("/{project_id}")
async def update_project(project_id: str, request: Request) -> JSONResponse:
    """Cambios con la revisión que el cliente vio; si otra pestaña lo cambió antes → 409 con la versión actual."""
    from app.memory import project_store as ps
    body = await request.json()
    try:
        return JSONResponse(ps.update(project_id, body.get("changes") or {}, int(body.get("revision") or 0)))
    except ps.ConflictError as exc:
        return JSONResponse(status_code=409, content={"error_key": "err.conflict", "current": exc.current})
    except (pj.ProjectError, ValueError) as exc:
        return _err(exc)


@router.delete("/{project_id}")
async def delete_project(project_id: str, request: Request) -> JSONResponse:
    from app.memory import project_store as ps
    try:
        return JSONResponse({"deleted": ps.delete(project_id, getattr(request.app.state, "memory_store", None))})
    except pj.ProjectError as exc:
        return _err(exc)


@router.post("/{project_id}/open-folder")
async def open_project_folder(project_id: str) -> JSONResponse:
    """Open only the registered project's local file store, never a supplied path."""
    from app.memory import project_store
    from app.core import storage_report
    try:
        folder = pj.project_root(project_id)
        expected = pj._data_dir().resolve() / "projects" / project_id / "files"
        if folder.resolve(strict=True) != expected or not folder.is_dir() or not project_store.get(project_id):
            return _err(ValueError("Unknown project folder"), 404)
        return JSONResponse({"opened": storage_report.open_in_file_manager(folder)})
    except (pj.ProjectError, OSError, RuntimeError):
        return _err(ValueError("Unavailable project folder"), 404)
