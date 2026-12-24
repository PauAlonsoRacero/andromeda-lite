"""
Rutas del workspace de archivos de Andromeda.

Exponen el acceso al sistema de archivos local (crear / leer / modificar /
borrar / mover) de forma segura. El borrado es reversible por defecto
(papelera). Todas las operaciones quedan confinadas al workspace.
"""

from __future__ import annotations

import asyncio
import contextvars
import functools
import logging
import os
from app.platform_support.pools import RuntimeExecutor

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, FileResponse
from app.core.workspace import Workspace, WorkspaceEncodingError, WorkspaceError, get_workspace_root, _resolve_inside

logger = logging.getLogger("andromeda.files")
router = APIRouter()

# Content-types para servir/renderizar artefactos directamente en el navegador.
_MIME = {
    "html": "text/html", "htm": "text/html", "css": "text/css",
    "js": "application/javascript", "json": "application/json",
    "txt": "text/plain", "md": "text/markdown", "csv": "text/csv",
    "svg": "image/svg+xml", "png": "image/png", "jpg": "image/jpeg",
    "jpeg": "image/jpeg", "gif": "image/gif", "webp": "image/webp",
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}


def _ws() -> Workspace:
    return Workspace(root=get_workspace_root())


# V2-PERF-01: la E/S de disco (copiar/borrar/restaurar árboles, escribir con versión + SQLite) corre en un pool ACOTADO fuera del bucle
# de eventos, para que /health y los SSE no se congelen. VersionStore abre SQLite con check_same_thread=False y su propio RLock:
# usarlo desde estos hilos es legal. Las operaciones que MODIFICAN van con `shield`: si el cliente cancela, el hilo no se puede
# detener, así que la operación termina entera (nunca a medias) y su resultado se descarta; no se reintenta a ciegas.
_IO_POOL = RuntimeExecutor(workers=4, name="andromeda-files")


def close_pool() -> None:
    _IO_POOL.shutdown(wait=False, cancel_futures=True)


async def _io(fn, *args, mutating: bool = False, **kw):
    ctx = contextvars.copy_context()
    fut = asyncio.get_running_loop().run_in_executor(_IO_POOL, functools.partial(ctx.run, functools.partial(fn, *args, **kw)))
    return await (asyncio.shield(fut) if mutating else fut)


@router.get("/root")
async def workspace_root(request: Request) -> JSONResponse:
    """Devuelve la ruta del workspace actual."""
    from app.core.workspace import sync_provider
    raiz = get_workspace_root()
    return JSONResponse({"root": str(raiz), "sync_provider": sync_provider(raiz)})       # DBG-034: aviso si la carpeta se sincroniza


@router.put("/root")
async def set_workspace_root(request: Request) -> JSONResponse:
    """Elige la carpeta de trabajo del agente (dentro de tu carpeta personal). Cuerpo: {"path": "/Users/tu/Carpeta"}; vacío = la de por defecto."""
    from app.core.workspace import WorkspaceError, clear_workspace_choice, set_workspace_choice
    body = await request.json()
    ruta = str((body or {}).get("path") or "").strip()
    if not ruta:
        clear_workspace_choice()
        return JSONResponse({"root": str(get_workspace_root()), "custom": False})
    try:
        return JSONResponse({"root": str(set_workspace_choice(ruta)), "custom": True})
    except WorkspaceError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)


@router.get("/list")
async def list_files(request: Request) -> JSONResponse:
    """Lista archivos y carpetas. Query opcional: ?path=subcarpeta"""
    subpath = request.query_params.get("path", "")
    try:
        items = await asyncio.to_thread(_ws().list, subpath)     # F1: recorrer disco fuera del bucle de eventos
        return JSONResponse({"files": [i.to_dict() for i in items]})
    except WorkspaceError as e:
        return JSONResponse(status_code=400, content={"error": str(e)})


@router.get("/read")
async def read_file(request: Request) -> JSONResponse:
    """Lee un archivo de texto. Query: ?path=archivo.txt"""
    path = request.query_params.get("path", "")
    try:
        ws = _ws()
        content = await _io(lambda: ws.read(path))
        # 30-nov: la vista sabe la codificación (Windows-1252/Latin-1 se leen y se guardan en la suya)
        return JSONResponse({"path": path, "content": content, "encoding": await _io(lambda: ws.encoding_of(path))})
    except WorkspaceError as e:
        return JSONResponse(status_code=400, content={"error": str(e)})


_ACTIVE_EXTS = frozenset({"html", "htm", "xhtml", "svg", "xml"})


def _content_disposition(filename: str) -> str:
    """RFC 6266/5987: nombre ASCII escapado + forma filename*=UTF-8''… (F40)."""
    from urllib.parse import quote
    ascii_name = (filename.encode("ascii", "ignore").decode("ascii")
                  .replace("\\", "_").replace('"', "_").replace("\r", "").replace("\n", "")
                  ) or "archivo"
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename, safe='')}"


def _root_for(request: Request):
    """Carpeta de la que se sirve: la del proyecto si el archivo se creó en un chat de proyecto (?project=ID), si no la de trabajo."""
    pid = request.query_params.get("project", "")
    if pid:
        from app.memory.projects import ProjectError, project_root
        try:
            return project_root(pid)
        except ProjectError:
            pass
    return get_workspace_root()


def _served_file(request: Request, path: str):
    """Archivo que se enseña o descarga. Con ?folder=ID sale de esa carpeta de Andromeda Code (nunca de otra) y sin archivos sensibles."""
    fid = request.query_params.get("folder", "")
    if fid:
        from app.routes.codefiles import served_path
        return served_path(fid, path)
    return _resolve_inside(_root_for(request), path)


@router.post("/actions/approve")
async def approve_file_action(request: Request) -> JSONResponse:
    """P6: el usuario aprueba UNA acción de archivo pendiente (hash exacto, caduca a los 120 s) y se ejecuta ahora."""
    body = await request.json()
    digest = str(body.get("digest") or "")
    from app.security import permissions as _perm
    pendiente = _perm.APPROVALS.pending(digest)
    if pendiente and pendiente.get("kind") == "mcp_call":              # SEC-07: llamada MCP del chat aprobada por el usuario
        manager = getattr(request.app.state, "mcp_manager", None)
        sid, real = pendiente.get("server") or None, pendiente.get("real") or pendiente["tool"]
        args = pendiente.get("args") if isinstance(pendiente.get("args"), dict) else {}
        herr = manager.find_tool(sid, real) if (manager is not None and sid) else None
        if herr is None:                                              # V2-SEC-01: el destino aprobado ya no existe tal cual
            return JSONResponse(status_code=410, content={"ok": False, "error_key": "perm.expired"})
        from app.execution.mcp_policy import approval_context, riesgo_exacto
        if (pendiente.get("ctx") or {}) != approval_context(sid, herr):   # POST-HAR-01: el servidor se reconectó con otra definición
            return JSONResponse(status_code=410, content={"ok": False, "error_key": "perm.expired"})
        riesgo, ann = riesgo_exacto(manager, sid, real, herr, args)
        dec = _perm.revalidate(_perm.ToolCall("model", pendiente["tool"], args, taint=bool(pendiente.get("taint")), risk=riesgo,
                                              annotations=ann, context=pendiente.get("ctx") or {}))
        if dec.kind == "deny" or dec.digest != digest or not _perm.APPROVALS.approve(digest) or not _perm.APPROVALS.consume(digest):
            return JSONResponse(status_code=410, content={"ok": False, "error_key": "perm.expired"})
        from app.browser import handoff as _ho
        if _ho.is_browser_server(sid) and _ho.HANDOFF.gate(real, args) is not None:   # NEW-15: navegador cedido o acción incierta
            return JSONResponse(status_code=409, content={"ok": False, "error_key": "err.handoff_bad_state"})
        r = await manager.call_tool(real, args, sid)                  # el MISMO par servidor+herramienta que se aprobó
        if _ho.is_browser_server(sid):
            _ho.HANDOFF.record(real, args, ok=not r.is_error, error=str(r.error_msg or ""))
        return JSONResponse({"action": "mcp", "ok": not r.is_error, "detail": (r.error_msg if r.is_error else r.text)[:300],
                             "tool": pendiente["tool"], "path": ""})
    from app.execution.file_actions import approve_pending
    res = await asyncio.to_thread(approve_pending, digest)
    if res is None:
        return JSONResponse(status_code=410, content={"ok": False, "error_key": "perm.expired"})
    return JSONResponse(res)


@router.get("/raw")
async def raw_file(request: Request):
    """Sirve el archivo con su content-type real para PREVISUALIZARLO
    (HTML renderizado, imágenes, PDF) o DESCARGARLO (?download=1).

    Esto es lo que da sentido al panel de Artefactos: un HTML generado se ve
    renderizado en un iframe, no como código en crudo.
    """
    path = request.query_params.get("path", "")
    download = request.query_params.get("download") in ("1", "true", "yes")
    try:
        abs_path = _served_file(request, path)
        if not abs_path.exists() or not abs_path.is_file():
            return JSONResponse(status_code=404, content={"error_key": "err.not_found"})
        ext = abs_path.suffix.lstrip(".").lower()
        media = _MIME.get(ext, "application/octet-stream")
        filename = abs_path.name
        # Sin caché: el visor carga siempre la misma URL, y el navegador servía
        # la primera versión del archivo aunque se hubiera modificado ("la página
        # se ve igual" cuando sí había cambiado).
        headers = {"Cache-Control": "no-store, max-age=0", "X-Content-Type-Options": "nosniff"}
        # F22: un HTML/SVG/XML servido por /raw ejecutaría scripts con el ORIGEN
        # de la API. Se aísla igual que /view/ (sandbox sin allow-same-origin).
        if ext in _ACTIVE_EXTS:
            from app.core.preview_csp import csp as _csp
            headers["Content-Security-Policy"] = _csp(False)
        if download:
            headers["Content-Disposition"] = _content_disposition(filename)
        return FileResponse(str(abs_path), media_type=media, headers=headers)
    except WorkspaceError as e:
        return JSONResponse(status_code=400, content={"error": str(e)})
    except HTTPException:                                     # carpeta de Code quitada, o archivo sensible
        raise
    except Exception as e:
        from app.security.errors import public_error
        return public_error(e, status=500, context="files")  # CORE-06


@router.get("/preview")
async def preview_file(request: Request):
    """Vista previa HTML APROXIMADA de un docx/xlsx/pptx/pdf (texto extraído en el lector aislado; sin scripts ni red)."""
    from fastapi.responses import HTMLResponse
    from app.core.doc_reader import DocError, read_document_isolated
    from app.docspec.preview import preview_html
    path = request.query_params.get("path", "")
    try:
        abs_path = _served_file(request, path)
        if not abs_path.is_file():
            return JSONResponse(status_code=404, content={"error_key": "err.not_found"})
        if abs_path.suffix.lower() not in (".docx", ".xlsx", ".pptx", ".pdf"):
            return JSONResponse(status_code=400, content={"error": "formato sin vista previa"})
        res = await _io(read_document_isolated, str(abs_path))
    except (WorkspaceError, DocError) as e:
        return JSONResponse(status_code=400, content={"error": str(e)})
    return HTMLResponse(preview_html(res), headers={"Cache-Control": "no-store", "X-Frame-Options": "SAMEORIGIN",
                                                     "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'self'",
                                                     "X-Content-Type-Options": "nosniff"})


@router.post("/write")
async def write_file(request: Request) -> JSONResponse:
    """
    Crea o modifica un archivo.
    Body: {"path": "carpeta/archivo.txt", "content": "...", "overwrite": true}
    """
    body = await request.json()
    path = body.get("path", "")
    content = body.get("content", "")
    overwrite = bool(body.get("overwrite", True))
    if not isinstance(path, str) or not isinstance(content, str):
        return JSONResponse(status_code=400, content={"error_key": "err.invalid_input"})
    to_utf8 = bool(body.get("to_utf8"))                   # 30-nov: conversión explícita a UTF-8
    try:
        info = await _io(lambda: _ws().write(path, content, overwrite=overwrite, to_utf8=to_utf8), mutating=True)
        logger.info(f"write: {info.path} ({info.size} bytes)")
        return JSONResponse({"success": True, "file": info.to_dict()})
    except WorkspaceEncodingError as e:                   # no cabe en Windows-1252/Latin-1: se dice qué y cómo convertir
        return JSONResponse(status_code=400, content={"error": str(e), "encoding": e.encoding, "chars": e.chars[:50],
                                                      "convert_option": "to_utf8"})
    except WorkspaceError as e:
        return JSONResponse(status_code=400, content={"error": str(e)})


@router.post("/mkdir")
async def make_dir(request: Request) -> JSONResponse:
    """Crea una carpeta. Body: {"path": "nueva/carpeta"}"""
    body = await request.json()
    try:
        info = await _io(lambda: _ws().mkdir(body.get("path", "")), mutating=True)
        return JSONResponse({"success": True, "dir": info.to_dict()})
    except WorkspaceError as e:
        return JSONResponse(status_code=400, content={"error": str(e)})


@router.post("/move")
async def move_file(request: Request) -> JSONResponse:
    """Mueve/renombra. Body: {"src": "a.txt", "dst": "b.txt", "overwrite": false}"""
    body = await request.json()
    try:
        info = await _io(lambda: _ws().move(body.get("src", ""), body.get("dst", ""),
                                            overwrite=bool(body.get("overwrite", False))), mutating=True)
        return JSONResponse({"success": True, "file": info.to_dict()})
    except WorkspaceError as e:
        return JSONResponse(status_code=400, content={"error": str(e)})


@router.post("/copy")
async def copy_file(request: Request) -> JSONResponse:
    """Duplica un archivo. Body: {"src": "a.txt", "dst": "a copia.txt", "overwrite": false}"""
    body = await request.json()
    try:
        info = await _io(lambda: _ws().copy(body.get("src", ""), body.get("dst", ""),
                                            overwrite=bool(body.get("overwrite", False))), mutating=True)
        return JSONResponse({"success": True, "file": info.to_dict()})
    except WorkspaceError as e:
        return JSONResponse(status_code=400, content={"error": str(e)})


@router.post("/delete")
async def delete_file(request: Request) -> JSONResponse:
    """
    Borra un archivo o carpeta.
    Body: {"path": "archivo.txt", "permanent": false}

    Por defecto (permanent=false) es REVERSIBLE: el elemento va a una papelera
    interna. permanent=true borra de verdad y requiere confirm=true.
    """
    body = await request.json()
    path = body.get("path", "")
    permanent = bool(body.get("permanent", False))
    if permanent and not bool(body.get("confirm", False)):
        return JSONResponse(status_code=400, content={
            "error_key": "err.delete_needs_confirm",
        })
    try:
        result = await _io(lambda: _ws().delete(path, permanent=permanent), mutating=True)
        logger.info(f"delete: {path} (permanent={permanent})")
        return JSONResponse({"success": True, **result})
    except WorkspaceError as e:
        return JSONResponse(status_code=400, content={"error": str(e)})


@router.post("/restore")
async def restore_file(request: Request) -> JSONResponse:
    """Restaura de la papelera. Body: {"trash_id": "...", "dest": "opcional"}"""
    body = await request.json()
    try:
        info = await _io(lambda: _ws().restore(body.get("trash_id", ""), body.get("dest")), mutating=True)
        return JSONResponse({"success": True, "file": info.to_dict()})
    except WorkspaceError as e:
        return JSONResponse(status_code=400, content={"error": str(e)})



# ── Versiones y deshacer (§4.26) ──────────────────────────────────────────────
def _vs():
    return _ws().versions


@router.get("/versions")
async def file_versions(path: str) -> JSONResponse:
    """Historial de un archivo (más reciente primero)."""
    from app.data.version_store import VersionError
    try:
        _resolve_inside(get_workspace_root(), path)
    except WorkspaceError as e:
        return JSONResponse(status_code=400, content={"error": str(e)})
    try:
        return JSONResponse({"path": path, "versions": await _io(lambda: _vs().history(path))})
    except VersionError as e:
        return JSONResponse(status_code=400, content={"error": str(e)})


@router.get("/versions/draft")
async def version_draft(path: str, conv: str, change: int | None = None) -> JSONResponse:
    """Versiones de texto de esta ruta y conversación. Nunca recibe hashes ni escribe en disco."""
    from app.data.version_store import VersionError

    def load():
        ws = _ws()
        current = _resolve_inside(ws.root, path)
        vs = ws.versions
        if not current.is_file() or not conv or vs is None:
            raise VersionError("Archivo no disponible")
        ids = {cp["id"] for cp in vs.checkpoints(conv, limit=100)}
        rows = [r for r in vs.history(path) if r["cp"] in ids and r["after"] and r["op"] in {"create", "modify"}]
        if change is None:
            return {"versions": [{"id": r["id"], "ts": r["ts"]} for r in rows]}
        row = next((r for r in rows if r["id"] == change), None)
        if not row:
            raise VersionError("Versión no disponible para este archivo")
        data = vs.get(row["after"])
        if len(data) > 1024 * 1024 or b"\0" in data:
            raise VersionError("La versión no es texto editable de hasta 1 MiB")
        return {"draft": data.decode("utf-8")}

    try:
        return JSONResponse(await _io(load))
    except (WorkspaceError, VersionError, UnicodeDecodeError) as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})


@router.get("/versions/diff")
async def version_diff(a: str | None = None, b: str | None = None) -> JSONResponse:
    from app.data.version_store import VersionError
    try:
        return JSONResponse({"diff": await _io(lambda: _vs().diff(a or None, b or None))})
    except VersionError as e:
        return JSONResponse(status_code=400, content={"error": str(e)})


@router.get("/storage")
async def storage_info() -> JSONResponse:
    """Panel «Almacenamiento»: cuánto ocupan las versiones y cuántos puntos de control hay."""
    from app.data.version_store import KEEP_CHECKPOINTS, KEEP_DAYS, MAX_STORE_BYTES
    vs = _vs()
    # DBG-051: solo agregados en SQL (antes se traían hasta 100000 filas para contarlas), y fuera del bucle de eventos (DBG-050).
    def _datos():
        total, fijados, viejo = vs.db.execute("SELECT COUNT(*), COALESCE(SUM(pinned), 0), MIN(created) FROM checkpoints").fetchone()
        return total, int(fijados), viejo, vs.size_live(), vs.size()
    total, fijados, viejo, vivo, disco = await _io(_datos)
    return JSONResponse({"checkpoints": total, "pinned": fijados, "bytes": vivo, "bytes_on_disk": disco, "oldest": viejo,
                         "keep_checkpoints": KEEP_CHECKPOINTS, "keep_days": KEEP_DAYS, "max_bytes": MAX_STORE_BYTES})


@router.post("/storage/clean")
async def storage_clean(request: Request) -> JSONResponse:
    """Aplica la retención ahora. Body opcional: {"keep": N, "days": D}. Los puntos fijados nunca se borran."""
    try:
        body = await request.json()
    except ValueError:
        body = {}
    from app.data.version_store import KEEP_CHECKPOINTS, KEEP_DAYS
    try:                                                  # DBG-051: valor no numérico → 400, no 500
        keep = max(0, int((body or {}).get("keep", KEEP_CHECKPOINTS)))
        days = max(0, int((body or {}).get("days", KEEP_DAYS)))
    except (TypeError, ValueError, AttributeError, OverflowError):
        return JSONResponse(status_code=400, content={"error_key": "err.invalid_request", "error": "«keep» y «days» deben ser enteros"})
    from app.core.storage_report import purge_trash                    # DBG-036: la papelera también tiene retención
    gc = await _io(lambda: _vs().gc(keep=keep, days=days), mutating=True)
    papelera = await _io(lambda: purge_trash(get_workspace_root(), days), mutating=True)
    return JSONResponse({"success": True, **gc, "trash_removed": papelera["removed"], "trash_bytes_freed": papelera["bytes_freed"]})


@router.get("/checkpoints")
async def list_checkpoints(conv: str | None = None) -> JSONResponse:
    return JSONResponse({"checkpoints": _vs().checkpoints(conv)})


@router.get("/checkpoints/{cp}/manifest")
async def checkpoint_manifest(cp: int, conv: str) -> JSONResponse:
    from app.data.version_store import VersionError
    try:
        return JSONResponse(await _io(lambda: _vs().restore_manifest(cp, conv)))
    except VersionError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)


@router.post("/checkpoints/{cp}/confirm")
async def confirm_checkpoint(cp: int, body: dict) -> JSONResponse:
    from app.data.version_store import VersionError
    paths = body.get("paths")
    if not isinstance(paths, list) or not all(isinstance(p, str) for p in paths):
        return JSONResponse({"error": "Selección incorrecta"}, status_code=400)
    try:
        result = await _io(lambda: _vs().restore_confirmed(
            cp, body.get("conv"), body.get("manifest"), paths), mutating=True)
    except VersionError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    return JSONResponse(result, status_code=409 if result["conflicts"] else 200)


@router.post("/checkpoints/{cp}/restore")
async def restore_checkpoint(cp: int, request: Request) -> JSONResponse:
    """Deshace un punto de control. Body opcional: {"force": true}. Con conflictos devuelve 409."""
    from app.data.version_store import VersionError
    try:
        body = await request.json()
    except ValueError:
        body = {}
    try:
        r = await _io(lambda: _vs().restore(cp, force=bool((body or {}).get("force", False))), mutating=True)
    except VersionError as e:
        return JSONResponse(status_code=400, content={"error": str(e)})
    if r["conflicts"] and not r["restored"]:
        return JSONResponse(status_code=409, content={"error": "hay archivos editados a mano", **r})
    return JSONResponse({"success": True, **r})


@router.post("/checkpoints/{cp}/pin")
async def pin_checkpoint(cp: int, request: Request) -> JSONResponse:
    body = await request.json()
    _vs().pin(cp, body.get("label"), bool(body.get("pinned", True)))
    return JSONResponse({"success": True})


# Sandbox impuesto por el servidor: aunque la página se abra directamente, su
# origen queda aislado y sus scripts no pueden llamar a la API de Andromeda.
from app.core.preview_csp import headers as _preview_headers  # noqa: E402  (11.1: CSP sin scripts ni red por defecto)


@router.get("/view/{path:path}")
async def view(path: str, scripts: int = 0):
    """Vista previa por ruta real.

    Servir la página como /view/web/index.html (y no /raw?path=…) hace que sus
    recursos relativos —estilo.css, app.js, imágenes— se resuelvan bien. Word,
    Excel y CSV se convierten a HTML para poder verse.
    """
    from pathlib import Path as _P
    from fastapi.responses import HTMLResponse
    from app.core.doc_preview import CONVERTIBLES
    try:
        abs_path = _resolve_inside(get_workspace_root(), path)
    except WorkspaceError:
        return JSONResponse(status_code=400, content={"error_key": "err.invalid_path"})
    if not abs_path.is_file():
        return JSONResponse(status_code=404, content={"error_key": "err.not_found"})
    conv = CONVERTIBLES.get(_P(abs_path).suffix.lower())
    if conv:
        try:
            return HTMLResponse(conv(abs_path), headers=_preview_headers(".html", converted=True))
        except Exception as exc:                          # noqa: BLE001
            logger.warning(f"No se pudo convertir {path}: {exc}")
            return JSONResponse(status_code=422, content={"error_key": "err.preview_failed"})
    from app.core.preview_inline import inline_page
    pagina = await _io(inline_page, path, abs_path, lambda r: _resolve_inside(get_workspace_root(), r), bool(scripts))
    if pagina is not None:
        return HTMLResponse(pagina, headers=_preview_headers(".html", scripts=bool(scripts)))
    return FileResponse(str(abs_path), headers=_preview_headers(_P(abs_path).suffix, scripts=bool(scripts)))


@router.post("/export")
async def export_to_downloads(request: Request) -> JSONResponse:
    """Copia un archivo a la carpeta Descargas del usuario.

    En la app de escritorio (pywebview) los enlaces de descarga no hacen nada:
    los botones "Descargar" de Artefactos y de la vista previa no funcionaban
    con Word, PDF o Excel. Se copia desde el propio backend.
    """
    from pathlib import Path as _P

    from app.execution.downloads import write_unique

    try:
        body = await request.json()
    except ValueError:
        return JSONResponse(status_code=400, content={"error_key": "err.invalid_input"})
    if not isinstance(body, dict):
        return JSONResponse(status_code=400, content={"error_key": "err.invalid_input"})
    rel = str(body.get("path") or "")
    pid = body.get("project_id")
    fid = str(body.get("folder") or "")
    try:
        if fid:
            from app.routes.code import _root as _code_root
            from app.routes.codefiles import served_path
            origen = served_path(fid, rel)
        elif pid:
            from app.memory import projects as pj
            origen = pj._inside(pj.project_root(pid), rel)
        else:
            origen = _resolve_inside(get_workspace_root(), rel)
    except HTTPException:                                 # carpeta de Code quitada, o archivo sensible
        raise
    except Exception:                                     # noqa: BLE001
        return JSONResponse(status_code=400, content={"error_key": "err.invalid_path"})
    if not origen.is_file():
        return JSONResponse(status_code=404, content={"error_key": "err.not_found"})
    descargas = _P.home() / "Downloads"
    from app.core.egress_bridge import EgressBlocked, Decision, bridge, http_error, max_bytes, mode

    proyecto = str(_code_root(fid) if fid else pid or get_workspace_root())

    def copy_export():
        import io

        gateway = bridge()
        with origen.open("rb") as source:
            if mode() == "off":
                return write_unique(descargas, origen.name, source)
            limit = max_bytes()
            data = source.read(limit + 1)
            if len(data) > limit:
                raise EgressBlocked(Decision("deny", [f"supera el tope de {limit} bytes para salir del proyecto"], ["tamano"], "export"))
            decision = gateway.guard_write(proyecto, descargas / origen.name, data, project=proyecto, export=True)
            with io.BytesIO(data) as contents:
                target = write_unique(descargas, origen.name, contents)
            gateway.after_write(proyecto, target, decision, project=proyecto)
            return target

    try:
        destino = await _io(copy_export, mutating=True)
    except EgressBlocked as exc:
        code, payload = http_error(exc)
        return JSONResponse(status_code=code, content=payload)
    except OSError:
        logger.exception("No se pudo exportar el archivo")
        return JSONResponse(status_code=500, content={"error_key": "err.internal"})
    return JSONResponse({"saved": str(destino), "name": destino.name})

# ── «Abrir en…» (PANE-04): sin shell, con la ruta validada dentro de la carpeta de trabajo ─────────────────────────────
OPEN_IN_APPS = ("default", "reveal", "vscode")
# DBG-024: «default» delegaría en el SO la ejecución de estos tipos (ejecutables, scripts, instaladores, accesos directos, paquetes .app).
OPEN_BLOCKED_EXTS = frozenset({
    "bat", "cmd", "com", "scr", "msi", "msp", "ps1", "psm1", "vbs", "vbe", "js", "jse", "wsf", "wsh", "hta", "reg", "lnk", "url", "exe",
    "command", "app", "pkg", "dmg", "sh", "bash", "zsh", "csh", "jar", "appimage", "desktop", "workflow", "action", "terminal", "scpt",
    "run", "bin", "dll", "cpl", "gadget", "inf", "pif",
    # SA-03 (28-nov): tipos que el SO ejecuta o que abren OTRO archivo/URL (un .fileloc apunta a un ejecutable y lo lanza; .tool lo
    # ejecuta Terminal; .iso/.img/.vhd montan sin la marca de la web).
    "fileloc", "inetloc", "webloc", "tool", "mobileconfig", "prefpane", "mpkg", "wflow", "scptd", "osax", "kext",
    "appref-ms", "settingcontent-ms", "msc", "chm", "hlp", "xll", "application", "appinstaller", "appx", "appxbundle", "msix",
    "msixbundle", "ps1xml", "psc1", "psd1", "ws", "mde", "diagcab", "library-ms", "searchconnector-ms", "jnlp", "iso", "img",
    "vhd", "vhdx", "flatpakref",
    # Ola 6 (4-dic): «abrir con la app del sistema» los ejecutaría o abriría contenido activo (intérpretes en Windows, macros de Office,
    # RDP, HTML/SVG con script en el navegador, scriptlets, consultas de Excel…). «Abrir» NO es «previsualizar»: la vista previa en la
    # app (iframe con sandbox) no pasa por aquí y sigue funcionando; `save_file` sigue guardando este código sin neutralizarlo.
    "py", "pyw", "pl", "rb", "php", "docm", "xlsm", "pptm", "rdp", "html", "htm", "svg", "wsc", "sct", "slk", "iqy", "pyz"})


def open_blocked(target) -> bool:
    n = target.name.lower()
    return target.suffix.lstrip(".").lower() in OPEN_BLOCKED_EXTS or n.endswith(".app") or (os.name != "nt" and target.suffix == "" and target.is_file() and os.access(target, os.X_OK))


def _open_in_argv(app_id: str, target) -> list[str] | None:
    import os
    import shutil
    import sys
    p = str(target)
    if app_id == "vscode":
        code = shutil.which("code")
        return [code, "-g", p] if code else None
    if sys.platform == "darwin":
        return ["open", "-R", p] if app_id == "reveal" else ["open", p]
    if os.name == "nt":
        return ["explorer", f"/select,{p}"] if app_id == "reveal" else None        # «default» usa os.startfile
    opener = shutil.which("xdg-open")
    return [opener, str(target.parent if app_id == "reveal" else target)] if opener else None


@router.post("/open-in")
async def open_in(request: Request) -> JSONResponse:
    """Body: {"path": "carpeta/archivo", "app": "default"|"reveal"|"vscode", "folder"?: id de carpeta de Code}. Nunca pasa por un shell."""
    import os
    import subprocess  # nosec B404 — argv sin shell
    body = await request.json()
    app_id = str(body.get("app") or "default")
    if app_id not in OPEN_IN_APPS:
        return JSONResponse(status_code=400, content={"error_key": "files.open_bad_app"})
    root = get_workspace_root()
    if body.get("folder"):                                   # PANE-04: archivos de la carpeta de Code (registrada), no del workspace
        from app.routes.code import _root as _code_root
        root = _code_root(str(body["folder"]))
    try:
        target = _resolve_inside(root, str(body.get("path") or ""))
    except WorkspaceError as e:
        return JSONResponse(status_code=400, content={"error": str(e)})
    if not target.exists():
        return JSONResponse(status_code=404, content={"error_key": "files.not_found"})
    if app_id == "default" and open_blocked(target):
        # Sin clave i18n propia (fr.js está al límite de su presupuesto): se reutiliza «No se pudo abrir el archivo» y `reason` da el motivo.
        return JSONResponse(status_code=409, content={"error_key": "files.open_failed", "reason": "files.open_blocked"})
    argv = _open_in_argv(app_id, target)
    try:
        if argv is None and os.name == "nt" and app_id == "default":
            os.startfile(str(target))  # type: ignore[attr-defined]  # nosec B606
        elif argv is None:
            return JSONResponse(status_code=409, content={"error_key": "files.open_unavailable"})
        else:
            from app.platform_support.env import DESKTOP, build_child_env
            subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
                             env=build_child_env("abrir-con", DESKTOP))  # nosec B603
    except OSError as exc:
        logger.warning(f"open-in: {type(exc).__name__}")
        return JSONResponse(status_code=500, content={"error_key": "files.open_failed"})
    return JSONResponse({"opened": True, "app": app_id})
