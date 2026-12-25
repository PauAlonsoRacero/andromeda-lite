"""API incremental de conversaciones (F53). El guardado completo sigue en /api/uistate."""
from __future__ import annotations

import asyncio
import json

from app.platform_support import paths as _paths
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

router = APIRouter(prefix="/api/chats", tags=["Chats"])
MAX_UI_CONVERSATIONS = 100          # el mismo tope que frontend/src/stores/chat.js


def _cs(request: Request):
    cs = getattr(request.app.state, "chat_store", None)
    if cs is None:
        raise HTTPException(503, "almacén de conversaciones no disponible")
    return cs


@router.get("")
async def listar(request: Request, q: str | None = None) -> JSONResponse:
    cs = _cs(request)
    if q:
        return JSONResponse(content={"results": await asyncio.to_thread(cs.search, q, k=10)})
    return JSONResponse(content={"conversations": await asyncio.to_thread(cs.summaries)})


@router.get("/search")
async def buscar(request: Request, q: str, project_id: str | None = None, since: str | None = None, until: str | None = None,
                 role: str | None = None, limit: int = 20, offset: int = 0) -> JSONResponse:
    """9.6.2 · búsqueda en el historial para la persona: filtros por proyecto, fecha y autor; fragmentos con la coincidencia marcada."""
    res = await asyncio.to_thread(_cs(request).search_history, q, project_id=project_id, since=since, until=until, role=role,
                                  limit=limit, offset=offset)
    return JSONResponse(content=res)


@router.post("/import")
async def importar(request: Request, dry_run: bool = False) -> JSONResponse:
    """C60: importa una exportación de ChatGPT, Claude o Gemini (Takeout). Body: {"file_base64": …} (.zip o .json).
    No pisa conversaciones ya importadas; `?dry_run=true` solo cuenta."""
    import base64

    from app.chats.importers import ImportError_, parse_export
    try:
        body = await request.json()
    except ValueError:
        body = None
    b64 = body.get("file_base64") if isinstance(body, dict) else None
    if not isinstance(b64, str):
        raise HTTPException(400, 'envía {"file_base64": …} con el .zip o .json de la exportación')
    try:
        raw = base64.b64decode(b64, validate=True)
        res = parse_export(raw)
    except (ValueError, ImportError_) as exc:
        raise HTTPException(400, str(exc)) from exc
    cs = _cs(request)
    existentes = {c["id"] for c in await asyncio.to_thread(cs.summaries)}
    nuevas = [c for c in res["conversations"] if c["id"] not in existentes]
    ya = len(res["conversations"]) - len(nuevas)
    # La interfaz conserva como mucho 100 conversaciones (guardarlas recorta el resto): no se importa lo que se perdería.
    libres = max(0, MAX_UI_CONVERSATIONS - len(existentes))
    nuevas = sorted(nuevas, key=lambda c: c["updatedAt"], reverse=True)
    if len(nuevas) > libres:
        nuevas = nuevas[:libres]
        res["warnings"].append(f"La interfaz guarda {MAX_UI_CONVERSATIONS} conversaciones como máximo: se importan las {libres} más recientes que caben.")
    if not dry_run:
        def _guardar_todas() -> None:
            for c in reversed(nuevas):                              # la más reciente queda arriba
                cs.upsert_conversation(c)
        await asyncio.to_thread(_guardar_todas)
    return JSONResponse({"source": res["source"], "found": len(res["conversations"]), "imported": 0 if dry_run else len(nuevas),
                         "new": len(nuevas), "already": ya, "skipped": res["skipped"],
                         "warnings": res["warnings"], "dry_run": dry_run})


@router.get("/{conv_id}")
async def obtener(conv_id: str, request: Request) -> JSONResponse:
    conv = await asyncio.to_thread(_cs(request).get, conv_id)
    if conv is None:
        raise HTTPException(404, "conversación no encontrada")
    return JSONResponse(content=conv)


@router.put("/{conv_id}")
async def guardar(conv_id: str, request: Request) -> JSONResponse:
    crudo = await request.body()                       # R4: parseo y guardado fuera del bucle (una conversación puede pesar MB)
    try:
        body = await asyncio.to_thread(json.loads, crudo) if len(crudo) > 65536 else json.loads(crudo)
    except ValueError as exc:
        raise HTTPException(400, "JSON inválido") from exc
    if not isinstance(body, dict):
        raise HTTPException(400, "se esperaba un objeto")
    body["id"] = conv_id
    ok = await asyncio.to_thread(_cs(request).upsert_conversation, body)
    return JSONResponse(content={"success": True, "stored": ok})


@router.patch("/{conv_id}")
async def renombrar(conv_id: str, request: Request) -> JSONResponse:
    try:
        body = await request.json()
    except ValueError as exc:
        raise HTTPException(400, "JSON inválido") from exc
    campos = body if isinstance(body, dict) else {}
    if not await asyncio.to_thread(lambda: _cs(request).update_fields(conv_id, **campos)):
        raise HTTPException(404, "conversación no encontrada o sin campos válidos")
    return JSONResponse(content={"success": True})


@router.post("/{conv_id}/messages")
async def anadir_mensaje(conv_id: str, request: Request) -> JSONResponse:
    try:
        body = await request.json()
    except ValueError as exc:
        raise HTTPException(400, "JSON inválido") from exc
    if not isinstance(body, dict) or "role" not in body:
        raise HTTPException(400, "mensaje inválido")
    if not await asyncio.to_thread(_cs(request).append_message, conv_id, body):
        raise HTTPException(404, "conversación no encontrada")
    return JSONResponse(content={"success": True})


def _purge_events(conv_id: str | None = None) -> None:
    """El registro de eventos se purga junto con la conversación (Fase 0.4). Un fallo aquí nunca impide borrar el chat."""
    try:
        from app.eventlog import get_eventlog
        log = get_eventlog(_paths.data_dir())
        log.purge(conv_id) if conv_id else log.purge_all()
        from app.data import turn_log
        turn_log.purge(_paths.data_dir(), conv_id)
        from app.agent import effect_journal
        effect_journal.purge(_paths.data_dir(), conv_id)
    except Exception:                                   # noqa: BLE001
        pass


@router.delete("/{conv_id}")
async def borrar(conv_id: str, request: Request) -> JSONResponse:
    if not await asyncio.to_thread(_cs(request).delete, conv_id):
        raise HTTPException(404, "conversación no encontrada")
    await asyncio.to_thread(_purge_events, conv_id)
    return JSONResponse(content={"success": True})
