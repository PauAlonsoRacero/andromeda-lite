"""routes/ad4_models.py — Adenda 4: cadena de suministro de modelos (IN-06) y servidor llama.cpp gestionado (BE-03).

Dos routers (cableado pendiente en `app/__init__.py`):
    app.include_router(ad4.supply_router,   prefix="/api/models-supply")
    app.include_router(ad4.llamacpp_router, prefix="/api/llamacpp")
Todo opcional: sin binario configurado y con `enabled` falso no arranca nada. Nada instala ni descarga.
"""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.core import model_manifest as mm
from app.platform_support import paths as _paths
from app.core.llamacpp_manager import LlamaCppManager

supply_router = APIRouter()
llamacpp_router = APIRouter()


def _manifest(request: Request) -> mm.Manifest:
    st = request.app.state
    if getattr(st, "ad4_manifest", None) is None:
        st.ad4_manifest = mm.Manifest(_paths.data_dir())
    return st.ad4_manifest


def _manager(request: Request) -> LlamaCppManager:
    st = request.app.state
    if getattr(st, "ad4_llamacpp", None) is None:
        st.ad4_llamacpp = LlamaCppManager(_paths.data_dir(), _manifest(request))
    return st.ad4_llamacpp


async def register_pull(app, model_name: str) -> dict | None:
    """on_success de model_pulls: registra el modelo descargado en el manifiesto (el SHA-256 se calcula fuera del bucle de eventos)."""
    st = app.state
    if getattr(st, "ad4_manifest", None) is None:
        st.ad4_manifest = mm.Manifest(_paths.data_dir())
    return await asyncio.to_thread(mm.register_ollama_pull, st.ad4_manifest, model_name)


def sweep_tick(app) -> str | None:
    """Mantenimiento periódico (lo llama el ciclo de tareas de `lifespan`): cierra llama.cpp por inactividad o si murió.
    Sin gestor creado o sin habilitar ni proceso en marcha no hace nada (no crea el gestor)."""
    m = getattr(app.state, "ad4_llamacpp", None)
    if m is None:
        return None
    if not m.config()["enabled"] and not m.status()["running"]:
        return None
    return m.sweep()


async def _body(request: Request) -> dict:
    try:
        b = await request.json()
    except Exception:                                         # noqa: BLE001
        return {}
    return b if isinstance(b, dict) else {}


def _err(msg: str, code: int = 400) -> JSONResponse:
    return JSONResponse({"error": str(msg)}, status_code=code)


# ── IN-06 ───────────────────────────────────────────────────────────────────────────────────────────────────────────
@supply_router.get("")
async def supply_list(request: Request) -> JSONResponse:
    return JSONResponse({"models": _manifest(request).list()})


@supply_router.post("/preview")
async def supply_preview(request: Request) -> JSONResponse:
    b = await _body(request)
    return JSONResponse(mm.preview_add(str(b.get("path") or ""), name=str(b.get("name") or ""), origin=str(b.get("origin") or "local"),
                                       license=str(b.get("license") or ""), config=b.get("config"), files=b.get("files")))


@supply_router.post("/register")
async def supply_register(request: Request) -> JSONResponse:
    b = await _body(request)
    try:
        e = _manifest(request).register_local(str(b.get("path") or ""), name=str(b.get("name") or ""), origin=str(b.get("origin") or "local"),
                                              repo=str(b.get("repo") or ""), quant=str(b.get("quant") or ""), license=str(b.get("license") or ""),
                                              config=b.get("config"), files=b.get("files"), license_ack=b.get("license_ack") is True,
                                              expected_sha256=str(b.get("sha256") or ""))
    except ValueError as exc:
        return _err(str(exc), 422)
    return JSONResponse(e)


@supply_router.post("/verify")
async def supply_verify(request: Request) -> JSONResponse:
    b = await _body(request)
    return JSONResponse(_manifest(request).verify(str(b.get("name") or "")))


@supply_router.delete("")
async def supply_remove(request: Request, name: str = "") -> JSONResponse:
    return JSONResponse({"removed": _manifest(request).remove(name)})


# ── BE-03 ───────────────────────────────────────────────────────────────────────────────────────────────────────────
@llamacpp_router.get("")
async def llama_status(request: Request) -> JSONResponse:
    m = _manager(request)
    c = m.config()
    return JSONResponse({**m.status(), "config": {k: v for k, v in c.items() if k != "measurements"}, "measurements": c["measurements"]})


@llamacpp_router.post("/config")
async def llama_config(request: Request) -> JSONResponse:
    try:
        c = _manager(request).set_config(await _body(request))
    except ValueError as exc:
        return _err(str(exc), 422)
    return JSONResponse({k: v for k, v in c.items() if k != "measurements"})


@llamacpp_router.post("/command")
async def llama_command(request: Request) -> JSONResponse:
    """Vista previa de la línea de comandos que se lanzaría (sin lanzar nada, sin clave)."""
    b = await _body(request)
    try:
        cmd = _manager(request).build_command(str(b.get("model") or ""), port=0)
    except ValueError as exc:
        return _err(str(exc), 422)
    return JSONResponse(cmd)


@llamacpp_router.post("/measurement")
async def llama_measurement(request: Request) -> JSONResponse:
    b = await _body(request)
    return JSONResponse(_manager(request).record_measurement(str(b.get("model") or ""), str(b.get("option") or ""),
                                                             b.get("baseline") or {}, b.get("candidate") or {}))


@llamacpp_router.post("/start")
async def llama_start(request: Request) -> JSONResponse:
    b = await _body(request)
    try:
        return JSONResponse(await asyncio.to_thread(_manager(request).start, str(b.get("model") or "")))
    except ValueError as exc:
        return _err(str(exc), 409)


@llamacpp_router.post("/stop")
async def llama_stop(request: Request) -> JSONResponse:
    return JSONResponse({"stopped": _manager(request).stop()})
