"""routes/share.py — compartir un chat como paquete local o HTML (11.3, opciones 1 y 3). No sube nada a ningún sitio."""
from __future__ import annotations

from app.platform_support import paths as _paths
import base64
import os
from pathlib import Path

from fastapi import APIRouter, Body, Request
from fastapi.responses import JSONResponse, Response

from app.core.workspace import get_workspace_root
from app.share import package as pkg

router = APIRouter(prefix="/api/share", tags=["share"])


def _data_dir() -> Path:
    return _paths.data_dir()


def _conv(request: Request, body: dict) -> dict:
    inline = body.get("conversation")
    if isinstance(inline, dict) and isinstance(inline.get("messages"), list):
        return inline
    store = getattr(request.app.state, "chat_store", None)
    c = store.get(str(body.get("conv_id") or "")) if store is not None else None
    if not c:
        raise pkg.ShareError("no encuentro ese chat")
    return c


def _err(exc: Exception) -> JSONResponse:
    return JSONResponse(status_code=400, content={"error": str(exc)})


@router.post("/preview")
async def preview(request: Request, body: dict = Body(...)) -> JSONResponse:
    try:
        return JSONResponse(pkg.preview(_conv(request, body), body.get("cut"), files=body.get("files") or [], workspace=get_workspace_root(),
                                        include_files=body.get("permission", "read") != "read" or bool(body.get("files")),
                                        rewrite_paths=body.get("rewrite_paths", True) is not False))
    except pkg.ShareError as exc:
        return _err(exc)


@router.post("/export")
async def export(request: Request, body: dict = Body(...)) -> Response:
    try:
        conv = _conv(request, body)
        fmt = body.get("format", "package")
        common = dict(mask_secrets=bool(body.get("mask_secrets")), confirm_findings=bool(body.get("confirm")),
                      rewrite_paths=body.get("rewrite_paths", True) is not False)
        if fmt == "html":
            html = pkg.to_html(conv, body.get("cut"), **common)
            return Response(html.encode("utf-8"), media_type="text/html; charset=utf-8",
                            headers={"Content-Disposition": 'attachment; filename="chat.html"', "Cache-Control": "no-store"})
        key = pkg.load_or_create_key(_data_dir() / "share_key.pem") if body.get("sign", True) else None
        data = pkg.build(conv, cut=body.get("cut"), permission=str(body.get("permission", "read")), files=body.get("files") or [],
                         workspace=get_workspace_root(), key=key, password=body.get("password") or None,
                         expires_days=body.get("expires_days"), **common)
        return Response(data, media_type="application/octet-stream",
                        headers={"Content-Disposition": 'attachment; filename="chat.andromeda-chat"', "Cache-Control": "no-store"})
    except pkg.ShareError as exc:
        return _err(exc)


@router.post("/import")
async def import_(body: dict = Body(...)) -> JSONResponse:
    """Valida el paquete y devuelve un chat NUEVO (fork) marcado como importado/no confiable. No guarda archivos ni ejecuta nada."""
    try:
        raw = base64.b64decode(str(body.get("data_b64") or ""), validate=True)
    except (ValueError, TypeError):
        return JSONResponse(status_code=400, content={"error": "datos no válidos (base64)"})
    try:
        imp = pkg.inspect(raw, body.get("password") or None, set(body.get("known_fingerprints") or []))
    except pkg.ShareError as exc:
        return _err(exc)
    files = {n: len(d) for n, d in imp.pop("files").items()}
    return JSONResponse({"conversation": pkg.to_new_conversation(imp), "signature": imp["signature"], "fingerprint": imp["fingerprint"],
                         "known_signer": imp["known_signer"], "manifest": imp["manifest"], "files": files, "note": imp["note"]})
