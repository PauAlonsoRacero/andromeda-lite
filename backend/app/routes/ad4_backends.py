"""routes/ad4_backends.py — /api/backends: perfiles, sondas y cadena de respaldo (AD4 BE-01/BE-02).

Nunca se acepta una URL arbitraria para sondear: solo backends ya guardados como perfil (validados, sin credenciales). Dar de alta un
perfil lo deja DESACTIVADO; activarlo exige la sonda de turno confirmada. El modelo no concede ni retira permisos por aquí.
"""
from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.providers import backend_caps, backend_chain, backend_iface, backend_probes, backend_profiles

router = APIRouter(prefix="/api/backends", tags=["Backends"])


class ProfileIn(BaseModel):
    id: str
    kind: str
    base_url: str
    label: str = ""
    allow_remote: bool = False
    api_key_env: str | None = None
    model_map: dict = Field(default_factory=dict)
    models: dict = Field(default_factory=dict)


class ProbeIn(BaseModel):
    model: str
    only: list[str] | None = None
    force: bool = True
    ctx_tokens: int = Field(2048, ge=256, le=32768)


class ModelIn(BaseModel):
    model: str


class ChainIn(BaseModel):
    order: list[str]


def _err(code: int, msg: str) -> JSONResponse:
    return JSONResponse({"ok": False, "error": msg}, status_code=code)


@router.get("")
async def list_backends() -> dict:
    profs = backend_profiles.load_all()
    return {"backends": [{**{k: v for k, v in p.__dict__.items() if k != "models"}, "probed_models": sorted(
                k.split("|", 1)[1] for k in backend_caps.entries(p.id))} for p in profs.values()],
            "chain": {"order": backend_profiles.get_chain_order(), "enabled": backend_chain.enabled(),
                      "state": {bid: backend_chain._STATE.get(bid, {}) for bid in profs}, "last_switch": backend_chain._LAST_SWITCH or None},
            "capabilities": list(backend_caps.CAP_NAMES)}


@router.post("/profiles")
async def add_profile(body: ProfileIn):
    p, err = backend_profiles.save_profile(body.model_dump())
    return _err(400, err) if err else {"ok": True, "backend": {"id": p.id, "enabled": False}, "next": "POST /api/backends/{id}/probe y luego /activate"}


@router.delete("/profiles/{backend_id}")
async def delete_profile(backend_id: str):
    return {"ok": backend_profiles.remove(backend_id)}


@router.get("/{backend_id}/capabilities")
async def capabilities(backend_id: str, model: str) -> dict:
    p = backend_profiles.get(backend_id)
    m = backend_profiles.backend_model(p, model) if p else model
    return {"backend_id": backend_id, "model": m, "entry": backend_caps.entry(backend_id, m),
            "capabilities": {n: backend_caps.get_capability(backend_id, m, n) for n in backend_caps.CAP_NAMES}}


@router.post("/{backend_id}/probe")
async def probe(backend_id: str, body: ProbeIn):
    p = backend_profiles.get(backend_id)
    if p is None:
        return _err(404, "backend desconocido")
    b = backend_iface.build(p)
    m = backend_profiles.backend_model(p, body.model)
    cfg = backend_probes.ProbeConfig(ctx_tokens=body.ctx_tokens)
    e = (await backend_probes.run_battery(b, m, cfg, body.only) if body.force else await backend_probes.ensure_probed(b, m, cfg))
    return {"ok": True, "backend_id": backend_id, "model": m, **e}


@router.post("/{backend_id}/activate")
async def activate(backend_id: str, body: ModelIn):
    ok, why = backend_profiles.activate(backend_id, body.model)
    return {"ok": True} if ok else _err(409, why or "no se puede activar")


@router.post("/{backend_id}/deactivate")
async def deactivate(backend_id: str):
    return {"ok": backend_profiles.deactivate(backend_id)}


@router.put("/chain")
async def set_chain(body: ChainIn):
    ok, why = backend_profiles.set_chain_order(body.order)
    return {"ok": True, "order": body.order} if ok else _err(400, why or "cadena no válida")


@router.get("/gate")
async def gate(backend_id: str, model: str, requires: str = "logprobs") -> dict:
    return backend_chain.feature_gate(backend_id, model, [r for r in requires.split(",") if r])
