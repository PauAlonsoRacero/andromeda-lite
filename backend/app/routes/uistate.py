"""
Estado de UI persistente en disco (clave-valor).

En el binario de escritorio (pywebview/WKWebView en macOS) localStorage NO
persiste de forma fiable entre arranques. Para que el tema, el idioma, la IA
configurada y las conversaciones se mantengan, los guardamos en el backend,
que escribe en la carpeta de datos del usuario (Application Support/Andromeda).

  GET  /api/uistate            → devuelve todo el estado guardado (dict); `?exclude_chats=1` omite la clave de conversaciones
  GET  /api/uistate/andromeda_conversations?summary=1 → solo RESÚMENES (sin mensajes; el chat completo: GET /api/chats/{id})
  GET  /api/uistate/{key}      → devuelve un valor
  PUT  /api/uistate/{key}      → guarda un valor  (body: {"value": <any>})
  DELETE /api/uistate/{key}    → borra un valor
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import tempfile
import threading
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.chats.store import CONV_KEY

router = APIRouter(prefix="/api/uistate", tags=["UIState"])
_lock = threading.Lock()


def _state_path(request: Request) -> Path:
    settings = request.app.state.settings
    base = Path(getattr(settings, "memory_db_path", "data/memory.db")).parent
    base.mkdir(parents=True, exist_ok=True)
    return base / "ui_state.json"


def _load(request: Request) -> dict:
    p = _state_path(request)
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict):                    # QA-10: JSON válido pero no un objeto: se trata como ilegible
            raise ValueError("ui_state.json no es un objeto")
        return data
    except Exception:
        _conservar_corrupto(p)
        return {}


def _conservar_corrupto(p: Path) -> None:
    """QA-10: un ui_state.json ilegible (apagón a mitad de escritura, disco dañado) no se pierde al guardar el siguiente ajuste:
    se conserva UNA copia `ui_state.json.corrupt-<fecha>` junto al archivo y se sigue con el estado vacío."""
    try:
        import shutil
        import time
        if not any(p.parent.glob(p.name + ".corrupt-*")):
            shutil.copy2(p, p.parent / f"{p.name}.corrupt-{time.strftime('%Y%m%d-%H%M%S')}")
    except OSError:
        pass


def _leer_todo(request: Request, cs, incluir_chats: bool = True) -> dict:
    """Hilo: lectura del JSON + lista de conversaciones (SQLite) sin bloquear el bucle. `incluir_chats=False` no toca SQLite
    (el arranque perezoso del frontend pide los resúmenes aparte y cada conversación completa al abrirla)."""
    with _lock:
        estado = _load(request)
    if not incluir_chats:
        estado.pop(CONV_KEY, None)
    elif cs is not None:
        estado[CONV_KEY] = cs.list_conversations()
    return estado


def _resumenes(cs) -> list[dict]:
    """Conversaciones SIN mensajes: id, título, fechas, proyecto, favorito y los campos ligeros de `extra` (tipo, archivada, vista…),
    más `messageCount` y `summary: true`. El frontend las marca como resumen y trae la completa al abrirla."""
    base = cs.summaries()
    try:
        c = cs._conn()
        try:
            extras = {i: e for i, e in c.execute("SELECT id, extra FROM conversations")}
        finally:
            c.close()
    except Exception:
        extras = {}
    out = []
    for r in base:
        try:
            conv = json.loads(extras.get(r["id"]) or "{}")
        except ValueError:
            conv = {}
        if not isinstance(conv, dict):
            conv = {}
        n = r.pop("messages", 0)
        conv.update({k: v for k, v in r.items() if v is not None})
        conv["messages"] = []
        conv["messageCount"] = n
        conv["summary"] = True
        out.append(conv)
    return out


def _truthy(v: str | None) -> bool:
    return (v or "").lower() in ("1", "true", "yes")


def _leer_uno(request: Request, key: str):
    with _lock:
        return _load(request).get(key)


def _borrar_uno(request: Request, key: str) -> None:
    with _lock:
        data = _load(request)
        data.pop(key, None)
        from app.data.retention import stamp_consent
        stamp_consent(data, key, False)                    # apagar o borrar el flag retira también la fecha de consentimiento
        _save(request, data)


def _chats(request: Request):
    """F53: las conversaciones viven en SQLite; esta clave se sirve desde allí."""
    return getattr(request.app.state, "chat_store", None)


def _save(request: Request, data: dict) -> None:
    """Escritura atómica (temporal único + fsync del FICHERO + os.replace). R4: sin fsync de la carpeta en cada ajuste: el
    renombrado es atómico, y si un apagón pierde justo la entrada de directorio queda el estado anterior (nunca uno a medias)."""
    p = _state_path(request)
    texto = json.dumps(data, ensure_ascii=False, indent=2)
    fd, tmp = tempfile.mkstemp(dir=str(p.parent), prefix=f".{p.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(texto)
            fh.flush()
            os.fsync(fh.fileno())
        if os.name != "nt":
            os.chmod(tmp, 0o600)
        os.replace(tmp, p)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def _put_generic(request: Request, key: str, value) -> None:
    """Fuera del bucle (hilo). R4: si el valor no cambia, no se reescribe el archivo (el frontend repite PUTs idénticos)."""
    with _lock:
        data = _load(request)
        from app.data.retention import stamp_consent
        previo = json.dumps(data, sort_keys=True, default=str)
        data[key] = value
        stamp_consent(data, key, value)                    # RET-04: fecha de consentimiento de contenido en trazas
        if json.dumps(data, sort_keys=True, default=str) == previo and _state_path(request).exists():
            return
        _save(request, data)


@router.get("")
async def get_all(request: Request) -> JSONResponse:
    incluir = not _truthy(request.query_params.get("exclude_chats"))
    estado = await asyncio.to_thread(_leer_todo, request, _chats(request), incluir)
    return JSONResponse(content={"state": estado})


@router.get("/{key}")
async def get_one(key: str, request: Request) -> JSONResponse:
    cs = _chats(request)
    if key == CONV_KEY and cs is not None:
        if _truthy(request.query_params.get("summary")):
            return JSONResponse(content={"key": key, "value": await asyncio.to_thread(_resumenes, cs), "summary": True})
        return JSONResponse(content={"key": key, "value": await asyncio.to_thread(cs.list_conversations)})
    return JSONResponse(content={"key": key, "value": await asyncio.to_thread(_leer_uno, request, key)})


@router.put("/{key}")
async def put_one(key: str, request: Request) -> JSONResponse:
    cs = _chats(request)
    if key == CONV_KEY and cs is not None:
        # R4: parseo (hasta 12 MB) y guardado en un hilo: el bucle async sigue sirviendo el streaming mientras tanto.
        crudo = await request.body()
        try:
            body = await asyncio.to_thread(json.loads, crudo) if len(crudo) > 65536 else json.loads(crudo)
        except ValueError:
            return JSONResponse(status_code=400, content={"error_key": "err.bad_json"})
        value = body.get("value") if isinstance(body, dict) else None
        if not isinstance(value, list):
            return JSONResponse(status_code=400, content={"error": "se esperaba una lista de conversaciones"})
        # Pérdida de datos: por defecto NO se borra lo que el cliente no envía (el frontend recorta a 100 chats / 12 MB).
        # Reemplazo total (con borrado) solo si se pide: PUT …?prune=true. El borrado normal es DELETE /api/chats/{id}.
        prune = request.query_params.get("prune", "").lower() in ("1", "true", "yes")
        n = await asyncio.to_thread(cs.replace_all, value, prune=prune)      # atómico; incógnito se descarta
        return JSONResponse(content={"key": key, "success": True, "stored": n, "pruned": prune})
    try:
        body = await request.json()
    except ValueError:
        return JSONResponse(status_code=400, content={"error_key": "err.bad_json"})
    value = body.get("value") if isinstance(body, dict) else None
    await asyncio.to_thread(_put_generic, request, key, value)
    return JSONResponse(content={"key": key, "value": value, "success": True})


@router.delete("/{key}")
async def delete_one(key: str, request: Request) -> JSONResponse:
    cs = _chats(request)
    if key == CONV_KEY and cs is not None:
        await asyncio.to_thread(cs.delete_all)
        from app.routes.chats import _purge_events
        await asyncio.to_thread(_purge_events)
        return JSONResponse(content={"key": key, "success": True})
    await asyncio.to_thread(_borrar_uno, request, key)
    return JSONResponse(content={"key": key, "success": True})
