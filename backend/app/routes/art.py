"""art.py — API de artefactos (ART-01..06). Todo contenido es no fiable: se valida por tipo y se sirve con CSP `sandbox`."""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from app.artifacts import kinds
from app.artifacts.kinds import ExportError
from app.artifacts.store import ArtifactError, Conflict, NotFound
from app.artifacts.tools import store

router = APIRouter(prefix="/api/art", tags=["Artefactos"])


def _err(exc: Exception):
    if isinstance(exc, NotFound):
        return HTTPException(404, str(exc))
    return HTTPException(400, str(exc))


@router.get("/types")
async def types() -> JSONResponse:
    return JSONResponse({"types": [{"id": k.name, "label": k.label, "formats": list(k.formats), "format_notes": dict(k.format_notes), "templates": list(k.templates)} for k in kinds.all_kinds()]})


@router.get("")
async def list_(project_id: str | None = None, unassigned: bool = False) -> JSONResponse:
    """Lista por índice (no abre contenidos). `project_id` filtra por proyecto; `unassigned=true`, los que no tienen (ART2-020)."""
    try:
        return JSONResponse({"artifacts": store().list(project_id or None, unassigned=unassigned)})
    except ArtifactError as exc:
        raise _err(exc) from exc


# ── papelera (ART2-020): rutas fijas ANTES de «/{aid}» ──
@router.get("/trash")
async def trash_list() -> JSONResponse:
    return JSONResponse({"trash": store().trash_list()})


@router.post("/trash/purge")
async def trash_purge_old(request: Request) -> JSONResponse:
    """Retención: borra definitivamente lo que lleva en la papelera más de `older_than_days` (por defecto 30)."""
    from app.artifacts.lifecycle import RETENTION_DAYS
    try:
        b = await request.json()
        days = float(b.get("older_than_days", RETENTION_DAYS)) if isinstance(b, dict) else float(RETENTION_DAYS)
        return JSONResponse(store().trash_purge(older_than_days=max(0.0, days)))
    except (ArtifactError, ValueError, TypeError) as exc:
        raise _err(exc) from exc


@router.post("/trash/{aid}/restore")
async def trash_restore(aid: str) -> JSONResponse:
    try:
        return JSONResponse(store().trash_restore(aid))
    except ArtifactError as exc:
        raise _err(exc) from exc


@router.post("/trash/{aid}/purge")
async def trash_purge_one(aid: str) -> JSONResponse:
    try:
        return JSONResponse(store().trash_purge(aid))
    except ArtifactError as exc:
        raise _err(exc) from exc


@router.post("")
async def create(request: Request) -> JSONResponse:
    b = await request.json()
    try:
        return JSONResponse(store().create(str(b.get("type") or ""), str(b.get("title") or ""), b.get("content"), template=b.get("template"), actor="user",
                                           project_id=b.get("project_id")))
    except (ArtifactError, ValueError) as exc:
        raise _err(exc) from exc


@router.get("/{aid}/capabilities")
async def capabilities(aid: str) -> JSONResponse:
    """Perfil de capacidades del tipo (herramientas visibles para el agente, archivos, red, ejecución). El tipo sale del almacén (ART2-022)."""
    from app.artifacts import capabilities as _caps
    try:
        return JSONResponse(_caps.profile_for_artifact(store(), aid).describe())
    except ArtifactError as exc:
        raise _err(exc) from exc


@router.get("/{aid}/manifest")
async def manifest(aid: str) -> JSONResponse:
    """Manifest verificable: ID, MIME, hash del contenido, productor, workspace (id opaco) y assets con hash recalculado."""
    from app.core.workspace import get_workspace_root
    try:
        return JSONResponse(store().manifest(aid, str(get_workspace_root())))
    except ArtifactError as exc:
        raise _err(exc) from exc


@router.get("/{aid}")
async def get(aid: str, cover: bool = False) -> JSONResponse:
    try:
        if cover:
            from asyncio import to_thread
            return JSONResponse(await to_thread(store().cover, aid), headers={"Cache-Control": "no-store"})
        a = store().get(aid)
        return JSONResponse({**a, "conflicts": store().conflicts(aid)})
    except ArtifactError as exc:
        raise _err(exc) from exc


@router.post("/{aid}/patch")
async def patch(aid: str, request: Request) -> JSONResponse:
    b = await request.json()
    try:
        actor, ops = str(b.get("actor") or "user")[:20], b.get("ops")
        if actor == "agent":                                         # lo que escribe el modelo se ensaya y, si hace falta, se repara (1.2)
            from app.artifacts import contract
            actual = store().get(aid)
            ops, _ = contract.prepare(actual["type"], actual["content"], ops)
        return JSONResponse(store().patch(aid, b.get("base_revision"), ops, actor=actor, coalesce=bool(b.get("coalesce")) and actor == "user"))
    except Conflict as exc:
        return JSONResponse({"conflict": exc.conflict_id, "current": exc.current, "paths": ["/" + "/".join(p) for p in exc.paths]}, status_code=409)
    except (ArtifactError, ValueError) as exc:
        raise _err(exc) from exc


@router.get("/{aid}/frame/{board}")
async def frame(aid: str, board: str) -> Response:
    """Visor aislado de un artboard (se carga en <iframe sandbox="allow-scripts">): origen opaco, sin red, CSP propia por cabecera."""
    import secrets

    from app.artifacts.kinds import design as _design
    try:
        art = store().get(aid)
        if art["type"] != "design":
            raise ArtifactError("solo los diseños tienen visor")
        nonce = secrets.token_urlsafe(16)
        html = _design.frame_html(art["content"], board, nonce)
    except (ArtifactError, ValueError) as exc:
        raise _err(exc) from exc
    return Response(html, media_type="text/html; charset=utf-8", headers={"Content-Security-Policy": _design.frame_csp(nonce), "X-Content-Type-Options": "nosniff",
                                                                           "Referrer-Policy": "no-referrer", "Cache-Control": "no-store"})


@router.post("/{aid}/markdown")
async def markdown(aid: str, request: Request) -> JSONResponse:
    """Editor de documentos: el Markdown del usuario se convierte a bloques y se guarda como un parche normal (con control de revisión)."""
    from app.artifacts.kinds import docs as _docs
    b = await request.json()
    try:
        art = store().get(aid)
        if art["type"] != "docs":
            raise ArtifactError("solo los documentos aceptan Markdown")
        spec = _docs.Docs().from_markdown(str(b.get("markdown") or ""), art["title"])
        ops = [{"op": "set", "path": "/blocks", "value": spec["blocks"]}]
        return JSONResponse(store().patch(aid, b.get("base_revision"), ops, actor="user"))
    except Conflict as exc:
        return JSONResponse({"conflict": exc.conflict_id, "current": exc.current, "paths": ["/" + "/".join(p) for p in exc.paths]}, status_code=409)
    except (ArtifactError, ValueError) as exc:
        raise _err(exc) from exc


@router.post("/{aid}/title")
async def set_title(aid: str, request: Request) -> JSONResponse:
    """Renombrar (barra del entorno). Cuenta como revisión nueva, sin tocar el contenido."""
    b = await request.json()
    title = str(b.get("title") or "").strip()
    if not title:
        return JSONResponse(status_code=400, content={"error": True, "error_key": "err.invalid_request"})
    try:
        return JSONResponse(store().set_title(aid, title))
    except ArtifactError as exc:
        raise _err(exc) from exc


@router.post("/{aid}/delete")
async def delete(aid: str) -> JSONResponse:
    """Borrar desde el menú del título: va a la papelera de artefactos (no se destruye)."""
    try:
        return JSONResponse(store().trash(aid))
    except ArtifactError as exc:
        raise _err(exc) from exc


@router.post("/{aid}/project")
async def set_project(aid: str, request: Request) -> JSONResponse:
    """Asigna (o quita, con `null`) el proyecto del artefacto (ART2-020)."""
    b = await request.json()
    try:
        return JSONResponse(store().set_project(aid, b.get("project_id")))
    except ArtifactError as exc:
        raise _err(exc) from exc


@router.post("/{aid}/purge")
async def purge(aid: str) -> JSONResponse:
    """Borrado COMPLETO e irreversible: historial, conflictos, assets y derivados (pasa por la papelera y la vacía)."""
    try:
        return JSONResponse(store().delete_permanently(aid))
    except ArtifactError as exc:
        raise _err(exc) from exc


@router.post("/{aid}/resolve")
async def resolve(aid: str, request: Request) -> JSONResponse:
    b = await request.json()
    try:
        return JSONResponse(store().resolve(aid, str(b.get("conflict") or ""), str(b.get("choice") or "")))
    except (ArtifactError, ValueError) as exc:
        raise _err(exc) from exc


@router.get("/{aid}/history")
async def history(aid: str, all: bool = False) -> JSONResponse:
    try:
        return JSONResponse({"history": store().history(aid, all_revisions=all)})
    except ArtifactError as exc:
        raise _err(exc) from exc


@router.post("/{aid}/restore")
async def restore(aid: str, request: Request) -> JSONResponse:
    b = await request.json()
    try:
        return JSONResponse(store().restore(aid, int(b.get("revision") or 0)))
    except (ArtifactError, ValueError) as exc:
        raise _err(exc) from exc


@router.get("/{aid}/export")
async def export(aid: str, fmt: str = "json", project_id: str | None = None) -> Response:
    try:
        data, mime, name = store().export(aid, fmt)
    except (ArtifactError, ValueError, ExportError) as exc:
        raise _err(exc) from exc
    from app.core.egress_bridge import EgressBlocked, bridge, http_error        # AND-71: la exportación pasa por el puente de salida
    try:
        bridge().guard_download(name, data, project=str(project_id or "artifacts"))
    except EgressBlocked as blk:
        code, payload = http_error(blk)
        return JSONResponse(status_code=code, content=payload)
    import hashlib
    hdrs = {"Content-Disposition": f"attachment; filename*=UTF-8''{name}", "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "sandbox", "Cache-Control": "no-store",
            "X-Content-SHA256": hashlib.sha256(data).hexdigest(), "X-Content-Length": str(len(data))}
    from app.artifacts import export_fidelity                                 # ART2-003: avisos de lo omitido y huella de contenido
    rep = export_fidelity.take_report()
    if rep:
        hdrs["X-Export-Fingerprint"] = rep["fingerprint"]["text_sha256"]
        if export_fidelity.header_value(rep):
            hdrs["X-Export-Warnings"] = export_fidelity.header_value(rep)
    return Response(data, media_type=mime, headers=hdrs)


@router.get("/{aid}/bundle")
async def bundle(aid: str, lang: str = "es", project_id: str | None = None) -> Response:
    """Todo para entregar, en un .zip: el editable, el PDF y una imagen por página. Lo que no se pueda sacar en este equipo se dice en LEEME.txt."""
    from urllib.parse import quote

    from app.artifacts import export_bundle
    from app.core.egress_bridge import EgressBlocked, bridge, http_error
    try:
        art = store().get(aid)
        data, faltan = await asyncio.to_thread(export_bundle.build, store(), art, lang=lang[:2])
    except (ArtifactError, ValueError) as exc:
        raise _err(exc) from exc
    name = quote(f"{art['title'][:60]}.zip", safe="")
    try:
        bridge().guard_download(name, data, project=str(project_id or "artifacts"))
    except EgressBlocked as blk:
        code, payload = http_error(blk)
        return JSONResponse(status_code=code, content=payload)
    return Response(data, media_type="application/zip", headers={"Content-Disposition": f"attachment; filename*=UTF-8''{name}", "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store",
                                                                 **({"X-Export-Warnings": quote(" · ".join(faltan)[:600])} if faltan else {})})


@router.get("/{aid}/package")
async def package(aid: str, request: Request, project_id: str | None = None) -> Response:
    """ART2-019: paquete `.andromeda-artifact` (firmado si hay `cryptography`; cifrado con la cabecera `X-Package-Password`, nunca en la URL).
    Pasa por el mismo puente de salida que las demás exportaciones."""
    from app.artifacts import artifact_package as _pkg
    from app.platform_support import paths as _paths
    from app.share import package as _share
    try:
        key = _share.load_or_create_key(_paths.data_dir() / "share_key.pem")
        data = _pkg.build_from_store(store(), aid, key=key, password=request.headers.get("x-package-password") or None,
                                     project=str(project_id or "artifacts"))
    except (ArtifactError, ValueError, _share.ShareError) as exc:
        raise _err(exc) from exc
    name = f"{aid}.andromeda-artifact.zip"                                          # es un zip: el puente evalúa el contenedor y cada pieza en claro
    import json as _json
    art = store().get(aid)
    parts = {f"{aid}.json": _json.dumps(art["content"], ensure_ascii=False).encode("utf-8")}
    for a in art.get("assets", []):
        try:
            parts[a["name"]] = store().asset_path(aid, a["name"]).read_bytes()
        except ArtifactError:
            continue
    from app.core.egress_bridge import EgressBlocked, bridge, http_error
    try:
        bridge().guard_download(name, data, project=str(project_id or "artifacts"), parts=parts)
    except EgressBlocked as blk:
        code, payload = http_error(blk)
        return JSONResponse(status_code=code, content=payload)
    import hashlib
    return Response(data, media_type="application/octet-stream",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{name}", "X-Content-Type-Options": "nosniff",
                             "Content-Security-Policy": "sandbox", "Cache-Control": "no-store", "X-Content-SHA256": hashlib.sha256(data).hexdigest()})


@router.post("/import-package")
async def import_package(request: Request) -> JSONResponse:
    """ART2-019: importa un paquete como artefacto NUEVO y no confiable (se valida con el Kind; nada se ejecuta). Cuerpo: {data_b64, password?, known_fingerprints?}."""
    import base64

    from app.artifacts import artifact_package as _pkg
    from app.share import package as _share
    b = await request.json()
    if not isinstance(b, dict):
        raise HTTPException(400, "cuerpo no válido")
    try:
        raw = base64.b64decode(str(b.get("data_b64") or ""), validate=True)
    except (ValueError, TypeError):
        raise HTTPException(400, "datos no válidos (base64)") from None
    try:
        res = _pkg.import_into(store(), raw, b.get("password") or None, set(b.get("known_fingerprints") or []))
    except (ArtifactError, ValueError, _share.ShareError) as exc:
        raise _err(exc) from exc
    return JSONResponse(res)


@router.post("/{aid}/refresh")
async def refresh(aid: str, request: Request) -> JSONResponse:
    """Panel de datos: ejecuta las consultas (solo lectura, sin red) EN UN HILO —la API sigue respondiendo— y guarda el resultado con su
    fecha, de forma atómica y bajo el bloqueo del artefacto. Cancelable con POST /{aid}/refresh/cancel; progreso en GET /{aid}/refresh/status."""
    import asyncio

    from app.artifacts import data_refresh as _jobs
    from app.artifacts.kinds import data as _data
    from app.core.workspace import get_workspace_root
    s = store()
    try:
        art = s.get(aid)
        if art["type"] != "data":
            raise ArtifactError("solo los paneles de datos se actualizan")
        job = _jobs.begin(aid, art["content"])
    except _jobs.Busy as exc:
        raise HTTPException(409, str(exc)) from exc
    except (ArtifactError, ValueError) as exc:
        raise _err(exc) from exc
    mcp_query = None
    if str(art["content"].get("source", "")).startswith("mcp:"):          # W4: fuente MCP → gestor del motor (pasarela + aprobación + huella)
        mgr, loop = getattr(request.app.state, "mcp_manager", None), asyncio.get_running_loop()
        if mgr is not None:
            from app.artifacts import provenance as _prov

            def _call(server: str, tool: str, args: dict) -> str:
                r = asyncio.run_coroutine_threadsafe(mgr.call_tool(tool, args, server_id=server), loop).result(timeout=90)
                if r.is_error:
                    raise RuntimeError(r.error_msg or "error de la fuente MCP")
                return r.text
            mcp_query = _prov.make_mcp_query(s, aid, mgr.find_tool, _call)
    try:
        res = await asyncio.to_thread(_jobs.run, job, s, art, get_workspace_root(), mcp_query)
    except _data.RefreshCancelled:
        return JSONResponse({"cancelled": True, **job.snapshot()}, status_code=409)
    except (ArtifactError, ValueError) as exc:
        raise _err(exc) from exc
    return JSONResponse(res)


@router.get("/{aid}/refresh/status")
async def refresh_status(aid: str) -> JSONResponse:
    from app.artifacts import data_refresh as _jobs
    try:
        store().get(aid)
    except ArtifactError as exc:
        raise _err(exc) from exc
    return JSONResponse(_jobs.status(aid))


@router.post("/{aid}/refresh/cancel")
async def refresh_cancel(aid: str) -> JSONResponse:
    from app.artifacts import data_refresh as _jobs
    try:
        store().get(aid)
    except ArtifactError as exc:
        raise _err(exc) from exc
    return JSONResponse({"cancelled": _jobs.cancel(aid)})


@router.get("/{aid}/data")
async def data_cache(aid: str) -> JSONResponse:
    s = store()
    try:
        s.get(aid)
    except ArtifactError as exc:
        raise _err(exc) from exc
    return JSONResponse(s.load_data_cache(aid))


@router.put("/{aid}/assets/{name}")
async def put_asset(aid: str, name: str, request: Request) -> JSONResponse:
    """Cuerpo JSON `{"data": "<base64>"}`: el middleware de seguridad solo admite JSON o multipart en las escrituras (un PUT binario daba 415)."""
    import base64
    import binascii
    try:
        b = await request.json()
        data = base64.b64decode(str(b.get("data") or ""), validate=True)
        return JSONResponse(store().add_asset(aid, name, data))
    except (ValueError, binascii.Error, AttributeError) as exc:
        raise HTTPException(400, "el cuerpo debe ser JSON con «data» en base64") from exc
    except ArtifactError as exc:
        raise _err(exc) from exc


@router.get("/{aid}/assets/{name}")
async def get_asset(aid: str, name: str) -> Response:
    s = store()
    try:
        p, meta, ok = s.asset_verified(aid, name)
    except ArtifactError as exc:
        raise _err(exc) from exc
    if not ok:       # el archivo en disco ya no coincide con el hash registrado: no se sirve
        raise HTTPException(409, "integridad del asset no verificada")
    from app.artifacts.assets import ATTACHMENT
    from app.artifacts.store import ASSET_MIME
    hdr = {"Content-Security-Policy": "sandbox", "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store", "X-Content-SHA256": str(meta.get("sha256"))}
    if p.suffix.lower() == ".svg":          # ART2-021: SVG saneado al subirlo; además se sirve sin scripts, sin estilos y sin red
        hdr["Content-Security-Policy"] = "sandbox; default-src 'none'; img-src data:; style-src 'none'"
    if p.suffix.lower() in ATTACHMENT:      # PDF y xlsx son adjuntos NO renderizados: solo se descargan
        hdr["Content-Disposition"] = f'attachment; filename="{p.name}"'
    return Response(p.read_bytes(), media_type=ASSET_MIME.get(p.suffix.lower(), "application/octet-stream"), headers=hdr)
