"""routes/imports.py — ECO-06: API del asistente de importación (ECO-05). Detectar → previsualizar → aprobar → importar → revertir.
Previsualizar no escribe nada. Al importar se exige la huella de lo que se previsualizó: si el origen cambió entremedias, se rechaza
(409) para que el usuario vuelva a revisar. Lo cancelable no deja rastro: el ZIP temporal se borra al cancelar o importar."""
from __future__ import annotations

import asyncio
import base64
import binascii
import json
import re
import shutil
import time
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from app.memory import import_dirs as _dirs
from app.security.body_limits import IMPORT_ZIP_B64
from app.importers import apply as iap
from app.importers import scan as isc
from app.routes.plugins import _reload, data_dir

router = APIRouter(prefix="/api/imports", tags=["imports"])
_ZID = re.compile(r"^[0-9a-f]{12}$")
MAX_ZIP_B64 = IMPORT_ZIP_B64
TMP_TTL = 3600


def _tmp(request: Request) -> Path:
    d = data_dir(request) / "imports_tmp"
    d.mkdir(parents=True, exist_ok=True)
    for old in d.iterdir():                                    # lo que se quedó a medias hace más de una hora se limpia
        try:
            if time.time() - old.stat().st_mtime > TMP_TTL:
                shutil.rmtree(old, ignore_errors=True)
        except OSError:
            pass
    return d


def _origin(request: Request, body: dict) -> Path:
    zid = str(body.get("zip_id") or "")
    if zid:
        if not _ZID.match(zid) or not (_tmp(request) / zid).is_dir():
            raise HTTPException(404, "el ZIP temporal ya no existe: vuelve a elegirlo")
        return _tmp(request) / zid
    raw = str(body.get("path") or "").strip()
    if not raw:
        raise HTTPException(400, "indica una carpeta o sube un ZIP")
    p = Path(raw).expanduser()
    if not p.is_absolute() or not p.is_dir():
        raise HTTPException(400, "la carpeta no existe o la ruta no es absoluta")
    r = p.resolve()
    if not _dirs.permitida(r, request):
        raise HTTPException(403, "carpeta fuera de las permitidas para importar (tu carpeta personal, el workspace y los proyectos). "
                                 "Concédela con «Permitir esta carpeta» (POST /api/imports/grant) o con ANDROMEDA_IMPORT_ALLOWED_DIRS")
    return r


@router.post("/grant")
async def grant(request: Request) -> JSONResponse:
    """Concede a esta sesión LEER una carpeta concreta para importar. Ruta de aprobación: solo la UI/humano (no el agente)."""
    try:
        body = await request.json()
    except ValueError as exc:
        raise HTTPException(400, "el cuerpo debe ser JSON") from exc
    try:
        r = _dirs.conceder(request, str((body or {}).get("path") or ""))
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return JSONResponse({"ok": True, "path": str(r)})


@router.get("/detect")
async def detect(request: Request) -> JSONResponse:
    """Sitios habituales donde puede haber algo que importar. Solo cuenta lo reconocido; no lee fuera de esos sitios."""
    cands: list[Path] = [Path.home() / ".claude", Path.home() / ".cursor", Path.home() / ".codex"]
    ws = getattr(request.app.state, "workspace", None) or getattr(getattr(request.app.state, "settings", None), "workspace", None)
    if ws:
        cands += [Path(ws), Path(ws) / ".claude"]
    out, seen = [], set()
    for c in cands:
        try:
            r = c.resolve()
            if r in seen or not r.is_dir():
                continue
            seen.add(r)
            rep = isc.preview(r)
        except (OSError, ValueError):
            continue
        if rep["items"]:
            out.append({"path": str(r), "sources": rep["sources"], "counts": rep["counts"]})
    return JSONResponse({"candidates": out})


def _extract_and_preview(raw: str, request: Request) -> dict:
    data = base64.b64decode(raw, validate=False)
    dest = iap.extract_zip(data, _tmp(request))
    try:
        return {"zip_id": dest.name, "preview": isc.preview(dest)}
    except (ValueError, OSError):
        shutil.rmtree(dest, ignore_errors=True)
        raise


@router.post("/zip")
async def upload_zip(request: Request) -> JSONResponse:
    try:
        body = await request.json()
    except ValueError as exc:
        raise HTTPException(400, "el cuerpo debe ser JSON") from exc
    if not isinstance(body, dict):
        raise HTTPException(400, "el cuerpo debe ser un objeto JSON")
    raw = body.get("zip_base64")
    if not isinstance(raw, str) or not raw or len(raw) > MAX_ZIP_B64:
        raise HTTPException(400, "ZIP vacío o demasiado grande")
    try:
        result = await asyncio.to_thread(_extract_and_preview, raw, request)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(400, str(exc)) from exc
    return JSONResponse(result)


@router.delete("/zip/{zid}")
async def cancel_zip(zid: str, request: Request) -> JSONResponse:
    if _ZID.match(zid):
        shutil.rmtree(_tmp(request) / zid, ignore_errors=True)
    return JSONResponse({"success": True})


@router.post("/preview")
async def preview(request: Request) -> JSONResponse:
    body = await request.json()
    try:
        return JSONResponse(isc.preview(_origin(request, body)))
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@router.post("/apply")
async def apply(request: Request) -> JSONResponse:
    body = await request.json()
    origin = _origin(request, body)
    try:
        prev = isc.preview(origin)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    if str(body.get("fingerprint") or "") != prev["fingerprint"]:
        raise HTTPException(409, "el origen ha cambiado desde que lo revisaste: vuelve a previsualizar")
    if body.get("confirm") is not True:
        raise HTTPException(400, "falta la confirmación expresa")
    try:
        res = iap.apply(origin, data_dir(request), activate=bool(body.get("activate")))
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    if body.get("zip_id"):
        shutil.rmtree(origin, ignore_errors=True)
    res["skills_loaded"] = _reload(request)
    return JSONResponse(res)


@router.get("")
async def list_imports(request: Request) -> JSONResponse:
    return JSONResponse({"imports": iap.list_imports(data_dir(request))})


@router.get("/sessions")
async def sessions_list(request: Request) -> JSONResponse:
    d = data_dir(request) / "imported_sessions"
    out = []
    for f in sorted(d.glob("*.json")) if d.is_dir() else []:
        try:
            s = json.loads(f.read_text(encoding="utf-8"))
            out.append({"id": s["id"], "title": s["title"], "source": s["source"], "messages": len(s["messages"]), "readonly": True})
        except (ValueError, KeyError):
            continue
    return JSONResponse({"sessions": out})


@router.get("/sessions/{sid}")
async def session_get(sid: str, request: Request) -> JSONResponse:
    f = data_dir(request) / "imported_sessions" / f"{Path(sid).name}.json"
    if not f.is_file():
        raise HTTPException(404, "sesión importada desconocida")
    return JSONResponse(json.loads(f.read_text(encoding="utf-8")))


@router.post("/{import_id}/revert")
async def revert(import_id: str, request: Request) -> JSONResponse:
    res = iap.revert(data_dir(request), import_id)
    if not res["ok"]:
        raise HTTPException(404, res["error"])
    res["skills_loaded"] = _reload(request)
    return JSONResponse(res)
