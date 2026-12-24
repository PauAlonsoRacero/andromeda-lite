"""routes/egress.py — AND-71: aprobación HUMANA de una escritura que el puente de salida detuvo (`ask`).

Emite un token de UN solo uso, ligado a ruta real + hash del contenido y con caducidad (core/egress_bridge.EgressBridge.grant_hash).
NO es una herramienta del agente: no está en el registro de herramientas y la ruta rechaza las llamadas internas del backend
(`x-andromeda-internal`) y exige confirmación explícita. El token solo sirve para ESA ruta con ESE contenido."""
from __future__ import annotations

import hashlib
import os

from fastapi import APIRouter, Body, Request
from fastapi.responses import JSONResponse

from app.core.egress_bridge import bridge

router = APIRouter(prefix="/api/egress", tags=["Egress"])


@router.post("/grant")
async def grant(request: Request, body: dict = Body(...)) -> JSONResponse:
    if request.headers.get("x-andromeda-internal"):
        return JSONResponse(status_code=403, content={"error_key": "err.files_policy"})       # nunca por una llamada interna
    if body.get("confirm") is not True:
        return JSONResponse(status_code=400, content={"error_key": "err.confirm_required"})
    path = str(body.get("path") or "")
    if not path or "\x00" in path or not os.path.isabs(path):
        return JSONResponse(status_code=400, content={"error_key": "err.invalid_path"})
    if isinstance(body.get("content"), str):
        digest = hashlib.sha256(body["content"].encode("utf-8")).hexdigest()
    else:
        digest = str(body.get("sha256") or "")
    try:
        token = bridge().grant_hash(path, digest)
    except ValueError:
        return JSONResponse(status_code=400, content={"error_key": "err.invalid_request"})
    return JSONResponse({"token": token, "path": os.path.realpath(path), "sha256": digest.lower(), "single_use": True,
                         "expires_in": 600})
