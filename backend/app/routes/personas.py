"""routes/personas.py — NEW-53: perfiles de agente (personas) versionados y su selección.

GET    /api/personas                         → perfiles (integrados y propios) y selecciones
POST   /api/personas {name, instructions, tools[]|null, model, budget{rounds,tokens,seconds}}
PUT    /api/personas/{id} {...}              → versión nueva (los integrados no se editan: se copian)
DELETE /api/personas/{id}
GET    /api/personas/{id}?version=N
PUT    /api/personas/bind {kind: conv|project, ref, persona|null}   → fija la versión actual
Un perfil solo restringe: herramientas ∩ las de la sesión y presupuesto mínimo; la política del usuario decide después.
"""
from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.agent import personas as ps
from app.platform_support import paths as _paths

router = APIRouter()


def _st() -> ps.PersonaStore:
    return ps.PersonaStore(_paths.data_dir())


def _err(code: int, key: str, detail: str = "") -> JSONResponse:
    return JSONResponse(status_code=code, content={"error_key": key, **({"detail": detail} if detail else {})})


async def _body(request: Request) -> dict:
    try:
        b = await request.json()
    except ValueError:
        return {}
    return b if isinstance(b, dict) else {}


@router.get("")
async def list_() -> JSONResponse:
    st = _st()
    return JSONResponse({"personas": st.list(), "bindings": st.bindings()})


@router.post("")
async def create(request: Request) -> JSONResponse:
    try:
        return JSONResponse(_st().create(await _body(request)))
    except ValueError as exc:
        return _err(422, "err.invalid_request", str(exc))


@router.put("/bind")
async def bind(request: Request) -> JSONResponse:
    b = await _body(request)
    try:
        r = _st().bind(str(b.get("kind") or ""), str(b.get("ref") or ""), (str(b["persona"]) if b.get("persona") else None))
    except ValueError as exc:
        return _err(422, "err.invalid_request", str(exc))
    except KeyError:
        return _err(404, "err.not_found")
    return JSONResponse({"binding": r})


@router.get("/{pid}")
async def get(pid: str, version: int | None = None) -> JSONResponse:
    p = _st().get(pid, version)
    return JSONResponse(p) if p else _err(404, "err.not_found")


@router.put("/{pid}")
async def update(request: Request, pid: str) -> JSONResponse:
    try:
        return JSONResponse(_st().update(pid, await _body(request)))
    except KeyError:
        return _err(404, "err.not_found")
    except ValueError as exc:
        return _err(409 if str(exc) == "builtin" else 422, "err.persona_builtin" if str(exc) == "builtin" else "err.invalid_request")


@router.delete("/{pid}")
async def delete(pid: str) -> JSONResponse:
    return JSONResponse({"deleted": True}) if _st().delete(pid) else _err(404, "err.not_found")
