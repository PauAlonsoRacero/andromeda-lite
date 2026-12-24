"""routes/code_env_profiles.py — Perfiles de entorno por carpeta de Andromeda Code (lógica en `code/env_profiles.py`).

GET    /api/code/env-profiles?folder=<id>             → {"profiles": [...], "default", "runtimes": [{name, available}]}
PUT    /api/code/env-profiles/{folder}/{name}         body {runtime, network, vars (dict o «CLAVE=valor» por línea), setup, description}
DELETE /api/code/env-profiles/{folder}/{name}         → quita el perfil (solo la configuración: no toca archivos)
POST   /api/code/env-profiles/{folder}/{name}/default → lo hace predeterminado de la carpeta
POST   /api/code/env-profiles/{folder}/{name}/setup   body {"confirm": true} → ejecuta el guion de preparación (la persona, nunca el agente)

Los perfiles viven en el directorio de datos, nunca en el repositorio. Las variables con pinta de secreto se rechazan.
"""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.execution import code_env_profiles as P

router = APIRouter(tags=["Code"])


def _data():
    from app.platform_support import paths
    return paths.data_dir()


def _store() -> P.ProfileStore:
    return P.ProfileStore(_data())


def _err(exc: P.ProfileError) -> JSONResponse:
    return JSONResponse(status_code=exc.status, content={"error": True, "error_key": f"envp.e_{exc.code}", "code": exc.code, "detail": exc.detail})


def _root(fid: str):
    from app.code.folders import FolderError, FolderRegistry
    try:
        return FolderRegistry(_data()).resolve(str(fid))
    except FolderError:
        return None


def _runtimes() -> list[dict]:
    from app.execution.code_env_provider import broker
    out = []
    for n, p in broker().providers.items():
        if n in P.RUNTIMES:
            try:
                ok = bool(p.available())
            except Exception:                           # noqa: BLE001 — un detector roto = no disponible
                ok = False
            out.append({"name": n, "available": ok})
    return out


@router.get("")
async def list_profiles(folder: str = "") -> JSONResponse:
    if not folder or _root(folder) is None:
        return _err(P.ProfileError("no_folder"))
    st = _store()
    f = st.folder(folder)
    return JSONResponse({"profiles": [st.public(folder, n) for n in sorted(f["profiles"])], "default": f["default"],
                         "runtimes": await asyncio.to_thread(_runtimes)})


async def _json(request: Request) -> dict:
    try:
        b = await request.json()
    except ValueError:
        return {}
    return b if isinstance(b, dict) else {}


@router.put("/{folder}/{name}")
async def put_profile(folder: str, name: str, request: Request) -> JSONResponse:
    if _root(folder) is None:
        return _err(P.ProfileError("no_folder"))
    try:
        return JSONResponse({"profile": _store().put(folder, name, await _json(request))})
    except P.ProfileError as exc:
        return _err(exc)


@router.delete("/{folder}/{name}")
async def delete_profile(folder: str, name: str) -> JSONResponse:
    if not _store().delete(folder, name):
        return _err(P.ProfileError("not_found", 404))
    return JSONResponse({"deleted": name})


@router.post("/{folder}/{name}/default")
async def set_default(folder: str, name: str) -> JSONResponse:
    try:
        _store().set_default(folder, name)
    except P.ProfileError as exc:
        return _err(exc)
    return JSONResponse({"default": name})


@router.post("/{folder}/{name}/setup")
async def run_setup(folder: str, name: str, request: Request) -> JSONResponse:
    b = await _json(request)
    if b.get("confirm") is not True:
        return JSONResponse(status_code=428, content={"error": True, "error_key": "envp.e_confirm", "code": "confirm"})
    root = _root(folder)
    if root is None:
        return _err(P.ProfileError("no_folder"))
    st = _store()
    prof = st.get(folder, name)
    if prof is None:
        return _err(P.ProfileError("not_found", 404))
    if not prof.get("setup"):
        return _err(P.ProfileError("no_setup", 409))
    status = await asyncio.to_thread(P.run_setup, prof, root)
    st.set_status(folder, name, status)
    return JSONResponse({"profile": st.public(folder, name), "status": status})
