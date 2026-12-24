"""/api/security — ajustes de seguridad por ámbitos (P48) y política efectiva (P6). Solo escribe el ámbito «usuario»."""
from __future__ import annotations

import json
import os

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

router = APIRouter(prefix="/api/security", tags=["Security"])

_EDITABLE = {"permissions.mode": ("never", "manual", "accept_edits", "auto"),
             "sandbox.network.mode": ("off", "allowlist", "on"),
             "sandbox.fail_if_unavailable": (True, False)}


@router.get("/settings")
async def get_settings() -> JSONResponse:
    from app.security import permissions
    from app.platform_support import security_settings
    r = security_settings.load()
    pol = permissions.current_policy()
    return JSONResponse({"settings": r.settings, "origin": r.origin, "locked": sorted(r.locked), "ignored": r.ignored,
                         "editable": {k: list(v) for k, v in _EDITABLE.items()},
                         "policy": {"sandbox": pol.sandbox.value, "approval": pol.approval.value, "network": pol.network.value},
                         "env_sensitive": __import__("app.platform_support.env", fromlist=["x"]).sensitive_in_environment()})


@router.put("/settings")
async def put_setting(request: Request) -> JSONResponse:
    """Cambia UN valor del ámbito usuario. Lo forzado por el administrador no se toca. Se registra en la auditoría."""
    from app.security import permissions
    from app.platform_support import security_settings
    body = await request.json()
    key, value = str(body.get("key") or ""), body.get("value")
    if key not in _EDITABLE or value not in _EDITABLE[key]:
        return JSONResponse(status_code=400, content={"error": "ajuste o valor no permitido"})
    if key in security_settings.load().locked:
        return JSONResponse(status_code=403, content={"error": "lo fija el administrador"})
    path = security_settings.user_path()
    data = security_settings._read(path)
    security_settings._set(data, key, value)
    from app.platform_support.fsutil import atomic_write_json  # CORE-04: 0600 desde el primer byte
    atomic_write_json(path, data, indent=1)
    permissions.audit().record("user", "security_settings", {"key": key, "value": value}, 0.0, True, 0, decision="cambio")
    return JSONResponse({"saved": True, "key": key, "value": value, "activation": "next_check"})
