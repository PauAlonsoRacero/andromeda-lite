"""GET /api/inference/health — salud de la inferencia (9.8.4) y perfil de carga fijo (9.8.3). Solo lectura."""
from __future__ import annotations

import logging

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.providers import ollama_http
from app.providers.health import assess_ps
from app.providers.load_profile import PROFILES

router = APIRouter(prefix="/api/inference", tags=["Inference"])
log = logging.getLogger("andromeda.inference_health")


async def fetch_ps(base_url: str) -> dict | None:
    try:
        async with ollama_http.session() as c:
            r = await c.get(f"{base_url.rstrip('/')}/api/ps", timeout=ollama_http.timeouts(3))
            return r.json() if r.status_code == 200 else None
    except Exception:                                     # noqa: BLE001
        return None


async def fetch_ps_ex(base_url: str) -> tuple[dict | None, bool]:
    """(ps, provider_error): provider_error = el proveedor respondió pero con fallo (≠ no responde)."""
    try:
        async with ollama_http.session() as c:
            r = await c.get(f"{base_url.rstrip('/')}/api/ps", timeout=ollama_http.timeouts(3))
            return (r.json(), False) if r.status_code == 200 else (None, True)
    except Exception:                                     # noqa: BLE001
        return None, False


async def fetch_installed(base_url: str) -> list[str] | None:
    try:
        async with ollama_http.session() as c:
            r = await c.get(f"{base_url.rstrip('/')}/api/tags", timeout=ollama_http.timeouts(3))
            return [m.get("name") or m.get("model") for m in (r.json().get("models") or [])] if r.status_code == 200 else None
    except Exception:                                     # noqa: BLE001
        return None


@router.get("/state")
async def state(request: Request, model: str = "", loading: bool = False) -> JSONResponse:
    """MOD-04: estado único del modelo (absent/loading/ready/degraded/error) con causa, acción y cambio automático."""
    from app.providers.model_state import model_state
    from app.routes.agent import _meter
    hw = getattr(request.app.state, "hardware", None)
    accel = str(getattr(hw, "acceleration", "") or "").lower()
    expect_gpu = any(x in accel for x in ("cuda", "rocm", "nvidia", "metal", "apple", "vulkan"))
    base = request.app.state.settings.ollama_base_url
    ps, perr = await fetch_ps_ex(base)
    installed = await fetch_installed(base) if ps is not None else None

    def last_usage(name: str):
        try:
            rows = _meter().recent(1, name)
            return rows[0] if rows else None
        except Exception:                                 # noqa: BLE001
            return None

    return JSONResponse(model_state(ps, desired=model or None, installed=installed, provider_error=perr, loading=loading,
                                    switch=getattr(request.app.state, "model_switch", None), recent_usage=last_usage,
                                    profiles=PROFILES, expect_gpu=expect_gpu))


@router.get("/health")
async def health(request: Request) -> JSONResponse:
    from app.routes.agent import _meter
    hw = getattr(request.app.state, "hardware", None)
    accel = str(getattr(hw, "acceleration", "") or "").lower()
    expect_gpu = any(x in accel for x in ("cuda", "rocm", "nvidia", "metal", "apple", "vulkan"))
    base = request.app.state.settings.ollama_base_url
    ps = await fetch_ps(base)

    def last_usage(model: str):
        try:
            rows = _meter().recent(1, model)
            return rows[0] if rows else None
        except Exception:                                 # noqa: BLE001
            return None

    out = assess_ps(ps, recent_usage=last_usage, profiles=PROFILES, expect_gpu=expect_gpu)
    out["profiles"] = PROFILES.snapshot()
    return JSONResponse(out)
