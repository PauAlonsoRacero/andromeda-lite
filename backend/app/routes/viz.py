"""routes/viz.py — /api/viz: datos, selección enlazada, edición, exportación y guardado de los gráficos del chat (1.2).

Ninguna ruta se llama sola: la interfaz pide datos, cambios o archivos cuando la persona pulsa el botón. Todo es local y de solo lectura
salvo `/pin`, que crea un artefacto.
"""
from __future__ import annotations

import asyncio
import json
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from app.viz.schema import VizError, normalize

router = APIRouter(prefix="/api/viz", tags=["viz"])
MAX_BODY = 8_000_000
MAX_IMAGE = 40_000_000      # un PNG animado de 150 fotogramas, en base64


async def _body(request: Request, top: int = MAX_BODY) -> dict:
    raw = await request.body()
    if len(raw) > top:
        raise HTTPException(413, "petición demasiado grande")
    try:
        b = json.loads(raw)
    except ValueError as exc:
        raise HTTPException(400, "JSON no válido") from exc
    if not isinstance(b, dict):
        raise HTTPException(400, "se esperaba un objeto")
    return b


def _name(title: str, ext: str) -> str:
    """«Órbita elíptica» → Orbita-eliptica.png: sin acentos, como el resto de archivos que guarda la app."""
    import unicodedata

    from app.artifacts.kinds import safe_name
    return safe_name("".join(c for c in unicodedata.normalize("NFKD", title) if not unicodedata.combining(c)) or "grafico", ext)


def _guard(name: str, data: bytes) -> JSONResponse | None:
    from app.core.egress_bridge import EgressBlocked, bridge, http_error
    try:
        bridge().guard_download(name, data, project="artifacts")
    except EgressBlocked as blk:
        code, payload = http_error(blk)
        return JSONResponse(status_code=code, content=payload)
    return None


async def _to_downloads(name: str, data: bytes) -> JSONResponse:
    from app.routes.save_file import _downloads_dir, _unique_path
    blocked = _guard(name, data)
    if blocked:
        return blocked

    def write() -> str:
        target = _unique_path(_downloads_dir(), name)
        target.write_bytes(data)
        return target.name
    try:
        return JSONResponse({"saved": True, "name": await asyncio.to_thread(write)})
    except OSError as exc:
        raise HTTPException(500, f"no se pudo guardar: {exc.strerror or exc}") from exc


def _spec(raw) -> dict:
    if not isinstance(raw, dict):
        raise HTTPException(400, "falta el gráfico")
    try:
        return normalize(raw, resolved=bool(raw.get("source")))
    except VizError as exc:
        raise HTTPException(400, str(exc)) from exc


async def _resolve(spec: dict) -> dict:
    from app.core.workspace import get_workspace_root
    from app.viz.databridge import resolve
    try:
        return await asyncio.to_thread(resolve, spec, get_workspace_root())
    except VizError as exc:
        raise HTTPException(409, str(exc)) from exc


async def _exact(spec: dict) -> tuple[dict, dict | None]:
    """Con origen, los datos y la procedencia se recalculan aquí: nunca se aceptan los que mande el cliente."""
    if not spec.get("source"):
        return spec, None
    r = await _resolve(spec)
    return r["spec"], r["provenance"]


@router.post("/resolve")
async def resolve_data(request: Request) -> JSONResponse:
    """Lee el archivo del proyecto que declara el gráfico y devuelve los datos calculados con su procedencia."""
    return JSONResponse(await _resolve(_spec((await _body(request)).get("spec"))))


@router.post("/cube")
async def linked(request: Request) -> JSONResponse:
    """Agregados por pares para la selección enlazada entre gráficos del mismo mensaje."""
    from app.core.workspace import get_workspace_root
    from app.viz.databridge import cube
    specs = (await _body(request)).get("specs")
    if not isinstance(specs, list) or len(specs) > 6:
        raise HTTPException(400, "faltan los gráficos")
    sources = [_spec(s).get("source") for s in specs]
    if not all(sources):
        raise HTTPException(400, "todos los gráficos deben declarar su origen")
    try:
        return JSONResponse(await asyncio.to_thread(cube, sources, get_workspace_root()))
    except VizError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/edit")
async def edit_chart(request: Request) -> JSONResponse:
    """Cambia un gráfico con una frase. El modelo local propone un JSON Patch; aquí se ensaya y se valida. No guarda nada."""
    from app.artifacts import env_llm
    from app.routes.art_extra import _env_model
    from app.viz import edit as _edit
    b = await _body(request)
    spec = _spec(b.get("spec"))
    if not env_llm.rate_ok("viz"):
        raise HTTPException(429, "demasiadas peticiones; espera un minuto")
    base, model = _env_model(request, b.get("model"))

    async def ask(msgs):
        return (await env_llm.run(base, model, msgs, 800, fmt=_edit.FORMAT))["text"]

    import httpx

    from app.providers.base import ProviderError
    try:
        return JSONResponse({**await _edit.edit(spec, b.get("instruction"), ask), "model": model})
    except VizError as exc:
        raise HTTPException(422, str(exc)) from exc
    except (ProviderError, httpx.HTTPError) as exc:
        raise HTTPException(503, f"el modelo «{model}» no responde: {str(exc)[:200] or type(exc).__name__}") from exc


@router.post("/export")
async def export_chart(request: Request) -> Response:
    """PowerPoint, Excel, Word, CSV o cuaderno marimo. `masked`: el gráfico llega anonimizado y no se vuelve a leer el archivo."""
    from app.viz import export as _export
    b = await _body(request)
    spec, fmt = _spec(b.get("spec")), str(b.get("format") or "")
    if b.get("masked"):
        spec.pop("source", None)
        prov = None
    else:
        spec, prov = await _exact(spec)
    png = b.get("png") if isinstance(b.get("png"), str) else None
    try:
        data = await asyncio.to_thread(_export.export, spec, fmt, prov, png)
    except VizError as exc:
        raise HTTPException(400, str(exc)) from exc
    name = _name(spec["title"], fmt)
    if b.get("save"):
        return await _to_downloads(name, data)
    blocked = _guard(name, data)
    return blocked or Response(data, media_type=_export.FORMATS[fmt], headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}", "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox", "Cache-Control": "no-store"})


@router.post("/image")
async def save_image(request: Request) -> JSONResponse:
    """Guarda en Descargas el PNG (o PNG animado) que ha dibujado la interfaz. Solo hace falta en la app de escritorio, donde no hay descarga del navegador."""
    import base64
    b = await _body(request, MAX_IMAGE)
    try:
        data = base64.b64decode(b.get("png") or "", validate=True)
    except (ValueError, TypeError) as exc:
        raise HTTPException(400, "imagen no válida") from exc
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise HTTPException(400, "imagen no válida")
    return await _to_downloads(_name(str(b.get("title") or "")[:120], "png"), data)


@router.post("/pin")
async def pin(request: Request) -> JSONResponse:
    """Guarda el gráfico como artefacto, con la consulta, el hash del archivo y la fecha de extracción cuando hay origen."""
    from app.artifacts.store import ArtifactError
    from app.artifacts.tools import store
    from app.viz.export import artifact
    b = await _body(request)
    spec = _spec(b.get("spec"))
    if not spec["series"] and not spec.get("source"):
        raise HTTPException(400, "el gráfico aún no tiene datos")
    spec, prov = await _exact(spec)
    kind, content = artifact(spec, prov)
    try:
        art = store().create(kind, spec["title"] or "Gráfico", content, actor="user", project_id=b.get("project_id"))
    except (ArtifactError, ValueError) as exc:
        raise HTTPException(400, str(exc)) from exc
    return JSONResponse({"id": art["id"], "type": art["type"], "title": art["title"]})
