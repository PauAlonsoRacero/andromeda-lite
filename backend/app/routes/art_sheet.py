"""art_sheet.py — ART2-012/013/018: valores de hoja sin guard de descarga e importación de archivos reales.

· GET  /api/art/{aid}/values?rev=N[&sheet=Nombre] — valores calculados + formato condicional. Es LECTURA para pintar la rejilla, no una descarga
  (no pasa por el puente de salida; `/export` sí). Caché: LRU por (almacén, id, revisión) —una revisión es inmutable— y ETag; con `rev`
  explícito la respuesta es `immutable`. `rev` distinta de la actual → 409 con la revisión vigente.
· POST /api/art/import — JSON {name, data_b64, title?, dry?}. Límite de tamaño ANTES de decodificar.
  `dry=1` solo devuelve el informe. Crea el artefacto con el Kind de destino (validación incluida).
"""
from __future__ import annotations

import base64
import hashlib
import json
import threading
from collections import OrderedDict

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response

from app.artifacts.importers import ImportRejected, import_file
from app.artifacts.importers.common import MAX_FILE_BYTES
from app.artifacts.store import ArtifactError, NotFound
from app.artifacts.tools import store

router = APIRouter(prefix="/api/art", tags=["Artefactos"])
_LRU: "OrderedDict[tuple, tuple[bytes, str]]" = OrderedDict()
_LOCK = threading.Lock()
_LRU_MAX = 48
_HDR = {"X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox"}


def _payload(art: dict) -> tuple[bytes, str]:
    from app.artifacts import sheet_engine as E
    book = E.evaluate_book(art["content"])
    body = json.dumps({"id": art["id"], "revision": art["revision"], "active": book["active"], "sheets": book["sheets"], "cycles": book["cycles"]},
                      ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return body, '"' + hashlib.sha256(body).hexdigest()[:24] + '"'


def clear_cache() -> None:
    with _LOCK:
        _LRU.clear()


@router.get("/{aid}/values")
def values(aid: str, request: Request, rev: int | None = None, sheet: str | None = None) -> Response:
    s = store()
    try:
        art = s.get(aid)
    except NotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    except ArtifactError as exc:
        raise HTTPException(400, str(exc)) from exc
    if art.get("type") != "sheet":
        raise HTTPException(400, "este artefacto no es una hoja")
    cur = art["revision"]
    if rev is not None and rev != cur:
        return JSONResponse(status_code=409, content={"error": "revision_desfasada", "revision": cur}, headers=_HDR)
    key = (str(getattr(s, "dir", "")), aid, cur)
    with _LOCK:
        hit = _LRU.get(key)
        if hit:
            _LRU.move_to_end(key)
    if hit is None:
        hit = _payload(art)
        with _LOCK:
            _LRU[key] = hit
            while len(_LRU) > _LRU_MAX:
                _LRU.popitem(last=False)
    body, etag = hit
    if sheet:
        d = json.loads(body)
        d["sheets"] = [x for x in d["sheets"] if x["name"].casefold() == sheet.casefold()]
        if not d["sheets"]:
            raise HTTPException(404, f"no existe la pestaña «{sheet}»")
        body = json.dumps(d, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        etag = '"' + hashlib.sha256(body).hexdigest()[:24] + '"'
    cache = "private, max-age=31536000, immutable" if rev is not None else "private, no-cache"
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers={"ETag": etag, "Cache-Control": cache, **_HDR})
    return Response(body, media_type="application/json", headers={"ETag": etag, "Cache-Control": cache, **_HDR})


def _keep_original(art: dict, data: bytes, report: dict) -> dict:
    from app.artifacts.kinds.sheet import ORIGINAL
    try:
        store().add_asset(art["id"], ORIGINAL, data)
    except ArtifactError as exc:                                 # demasiado grande para guardarlo: la hoja sirve igual, sin conservar lo que no se importa
        report["warnings"].append({"code": "original_not_kept", "where": ORIGINAL, "detail": str(exc)[:240], "count": 1})
        return art
    report["stats"]["original_kept"] = True
    return store().get(art["id"])


@router.post("/import")
async def import_(request: Request) -> JSONResponse:
    """Cuerpo JSON {name, data_b64, title?, dry?} (el middleware de seguridad solo admite JSON). El límite se aplica al tamaño decodificado."""
    cl = request.headers.get("content-length")
    if cl and cl.isdigit() and int(cl) > MAX_FILE_BYTES * 4 // 3 + 8192:
        raise HTTPException(413, f"el archivo pasa de {MAX_FILE_BYTES // 1024 // 1024} MiB")
    try:
        b = await request.json()
        name, title, dry = str(b.get("name") or ""), str(b.get("title") or ""), bool(b.get("dry"))
        raw = str(b.get("data_b64") or "")
        if len(raw) > MAX_FILE_BYTES * 4 // 3 + 8:
            raise HTTPException(413, f"el archivo pasa de {MAX_FILE_BYTES // 1024 // 1024} MiB")
        data = base64.b64decode(raw, validate=True)
    except HTTPException:
        raise
    except Exception:                                            # noqa: BLE001 - cuerpo no válido
        return JSONResponse(status_code=422, content={"error": "invalid", "detail": "cuerpo no válido: se espera {name, data_b64}"}, headers=_HDR)
    try:
        res = await run_in_threadpool(import_file, name, data, title or None)
    except ImportRejected as exc:
        return JSONResponse(status_code=422, content={"error": exc.code, "detail": str(exc)}, headers=_HDR)
    if dry:
        return JSONResponse({"type": res["type"], "title": res["title"], "report": res["report"]}, headers=_HDR)
    try:
        art = store().create(res["type"], res["title"], res["content"], actor="user")
        if res["type"] == "sheet" and name.lower().endswith(".xlsx"):      # se guarda el libro: al exportar se editan sus celdas y lo demás no se toca
            art = _keep_original(art, data, res["report"])
    except (ArtifactError, ValueError) as exc:
        return JSONResponse(status_code=422, content={"error": "invalid", "detail": str(exc)}, headers=_HDR)
    return JSONResponse({"artifact": art, "report": res["report"]}, headers=_HDR)
