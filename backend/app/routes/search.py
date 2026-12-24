"""Ajustes → Búsqueda web: proveedores, consentimiento y prueba (§4.23-2)."""
from __future__ import annotations

import time

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from app.core import search_settings as ss

router = APIRouter(prefix="/api/search", tags=["Search"])


@router.get("/settings")
async def get_settings() -> JSONResponse:
    st = ss.load()
    from app.security import secrets_store
    return JSONResponse({**st, "consented": ss.consented(), "providers_available": {
        k: {**v, "configured": (secrets_store.has_key(ss.BRAVE_KEY) if k == "brave" else
                                bool(ss.searxng_url()) if k == "searxng" else True)} for k, v in ss.PROVIDERS.items()},
        "disclosure": ss.disclosure(st["providers"])})


@router.get("/disclosure")
async def disclosure(providers: str | None = None) -> JSONResponse:
    lista = [p for p in (providers or "").split(",") if p] or None
    if lista and any(p not in ss.PROVIDERS for p in lista):
        raise HTTPException(400, "proveedor desconocido")
    return JSONResponse(ss.disclosure(lista))


@router.put("/settings")
async def put_settings(request: Request) -> JSONResponse:
    """Body: {"providers": [...], "searxng_url": "...", "brave_key": "...", "accept": true}.
    Sin accept=true no se guarda ningún consentimiento."""
    body = await request.json()
    providers = body.get("providers", ss.DEFAULT_PROVIDERS)
    if not isinstance(providers, list):
        raise HTTPException(400, "providers debe ser una lista")
    if body.get("brave_key"):
        from app.security import secrets_store
        secrets_store.set_key(ss.BRAVE_KEY, str(body["brave_key"]))
    if not body.get("accept"):
        return JSONResponse({"success": False, "needs_consent": True, "disclosure": ss.disclosure(providers)})
    try:
        st = ss.give_consent(providers, body.get("searxng_url"))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return JSONResponse({"success": True, **st})


@router.delete("/consent")
async def revoke() -> JSONResponse:
    ss.revoke()
    return JSONResponse({"success": True})


@router.post("/test")
async def test_provider(request: Request) -> JSONResponse:
    """Botón «Probar»: latencia y nº de resultados de cada proveedor elegido (sale a la red)."""
    from app.core import web_search as ws
    from app.security.netpolicy import OfflineError, policy
    body = await request.json() if request.headers.get("content-length") not in (None, "0") else {}
    nombres = body.get("providers") or ss.load()["providers"]
    motores = {"duckduckgo": ("duckduckgo-html", ws._search_ddg_html), "wikipedia": ("wikipedia", ws._search_wikipedia),
               "searxng": ("searxng", ws._search_searxng), "brave": ("brave", ws._search_brave)}
    out = {}
    for n in nombres:
        if n not in motores:
            continue
        eng, fn = motores[n]
        t = time.perf_counter()
        try:
            policy.guard("probar búsqueda", ws._ENGINE_HOSTS.get(eng, eng), "prueba")
            res = await fn("andromeda", 3, 8.0)
            out[n] = {"ok": bool(res), "results": len(res), "ms": round((time.perf_counter() - t) * 1000)}
        except OfflineError as exc:
            out[n] = {"ok": False, "error": str(exc)}
        except Exception as exc:                                  # noqa: BLE001
            out[n] = {"ok": False, "error": f"{type(exc).__name__}", "ms": round((time.perf_counter() - t) * 1000)}
    return JSONResponse({"results": out})
