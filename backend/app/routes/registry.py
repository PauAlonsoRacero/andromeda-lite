"""
registry.py (rutas) — API del Model Registry.

GET    /api/registry                    → lista de versiones registradas
POST   /api/registry                    → registrar {model, version?, eval_score?, notes?, digest?, parent_id?, metrics?, code_fingerprint?, eval_ref?, actor?}
POST   /api/registry/{id}/promote       → cambiar estado {stage, actor?, force?, reason?}  (409 regression_blocked / 403 approval_required)
POST   /api/registry/{id}/request-approval → {actor?, reason?}   solicita pasar a producción
POST   /api/registry/{id}/approve       → {approver?, approve?: bool, reason?}
GET    /api/registry/{id}/lineage       → cadena de antecesores
GET    /api/registry/{id}/compare       → comparación con la versión en producción (regresión)
GET    /api/registry/policy · PUT       → política {require_approval, regression_tolerance, self_approve}
GET    /api/registry/regressions        → candidatas en staging peores que producción
GET    /api/registry/report             → informe de auditoría (con SHA-256) del registro
GET    /api/registry/eval-history[?model=&refresh=1] → histórico comparable de eval/results (regresiones por modelo)
GET    /api/registry/audit[?format=md]  → informe de auditoría completo (registro, A/B, feedback, calidad, evaluaciones) con SHA-256
GET    /api/registry/production         → modelo actualmente en producción
DELETE /api/registry/{id}               → eliminar una versión
"""
import logging
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.mlops.registry import RegistryError

logger = logging.getLogger("andromeda.routes.registry")
router = APIRouter()


def _reg(request: Request):
    return getattr(request.app.state, "model_registry", None)


async def _body(request: Request) -> dict:
    try:
        b = await request.json()
        return b if isinstance(b, dict) else {}
    except Exception:                                              # noqa: BLE001
        return {}


def _err(e: RegistryError) -> JSONResponse:
    return JSONResponse(status_code=e.status, content={"error": e.code, "reason": e.code})


def _unavailable() -> JSONResponse:
    return JSONResponse(status_code=503, content={"error_key": "err.registry_unavailable"})


@router.get("")
async def list_versions(request: Request) -> JSONResponse:
    reg = _reg(request)
    if not reg:
        return JSONResponse(content={"versions": []})
    return JSONResponse(content={"versions": reg.list()})


@router.post("")
async def register_version(request: Request) -> JSONResponse:
    reg = _reg(request)
    if not reg:
        return _unavailable()
    body = await _body(request)
    model = (body.get("model") or "").strip()
    if not model:
        return JSONResponse(status_code=400, content={"error": "Falta 'model'"})
    m = body.get("metrics")
    try:
        entry = reg.register(
            model=model, version=body.get("version", ""), eval_score=body.get("eval_score"), notes=body.get("notes", ""),
            digest=str(body.get("digest") or ""), parent_id=str(body.get("parent_id") or ""),
            metrics=m if isinstance(m, dict) else None, code_fingerprint=str(body.get("code_fingerprint") or ""),
            eval_ref=str(body.get("eval_ref") or ""), actor=str(body.get("actor") or ""))
    except RegistryError as e:
        return _err(e)
    return JSONResponse(content=entry)


@router.get("/policy")
async def get_policy(request: Request) -> JSONResponse:
    reg = _reg(request)
    return JSONResponse(content=reg.policy() if reg else {})


@router.put("/policy")
async def put_policy(request: Request) -> JSONResponse:
    reg = _reg(request)
    if not reg:
        return _unavailable()
    body = await _body(request)
    try:
        return JSONResponse(content=reg.set_policy(**{k: v for k, v in body.items()
                                                      if k in ("require_approval", "regression_tolerance", "self_approve")}))
    except RegistryError as e:
        return _err(e)


@router.get("/regressions")
async def regressions(request: Request) -> JSONResponse:
    reg = _reg(request)
    return JSONResponse(content={"regressions": reg.regressions() if reg else []})


@router.get("/report")
async def report(request: Request) -> JSONResponse:
    reg = _reg(request)
    if not reg:
        return _unavailable()
    return JSONResponse(content=reg.audit_report())


def _eval_history(request: Request):
    """Histórico de evaluaciones (ENV-MLOPS-03): se crea al primer uso junto a los demás almacenes de MLOps.
    Vive aquí y no en routes/mlops.py porque ese router es solo Pro (editions: mlops_local) y el registro sí está en Lite."""
    eh = getattr(request.app.state, "eval_history", None)
    if eh is None:
        from pathlib import Path

        from app.platform_support import paths as _paths
        from app.mlops.eval_history import EvalHistory
        reg = _reg(request)
        base = Path(reg.path).parent if reg is not None else _paths.data_dir()
        eh = request.app.state.eval_history = EvalHistory(base / "eval_history.json")
    return eh


def _results_dir():
    from pathlib import Path
    d = Path(__file__).resolve().parents[3] / "eval" / "results"       # solo en el repo/desarrollo; empaquetado puede no existir
    return d if d.is_dir() else None


@router.get("/eval-history")
async def eval_history(request: Request, model: str = "", refresh: bool = False) -> JSONResponse:
    import asyncio
    eh = _eval_history(request)
    d = _results_dir()
    if d is not None and (refresh or not eh.runs()):
        await asyncio.to_thread(eh.scan, d)
    if model:
        return JSONResponse(content={"model": model, "runs": eh.runs(model), "comparison": eh.compare(model)})
    return JSONResponse(content={"models": eh.models(), "regressions": eh.regressions()})


@router.get("/audit")
async def audit(request: Request, format: str = "json"):
    import asyncio

    from fastapi.responses import PlainTextResponse

    from app.mlops import report as _report
    eh = _eval_history(request)
    d = _results_dir()
    if d is not None:
        await asyncio.to_thread(eh.scan, d)
    rep = await asyncio.to_thread(_report.build, request.app.state)
    if format == "md":
        return PlainTextResponse(_report.to_markdown(rep), media_type="text/markdown; charset=utf-8",
                                 headers={"Content-Disposition": "attachment; filename=andromeda_mlops_report.md"})
    return JSONResponse(content=rep)


@router.get("/production")
async def get_production(request: Request) -> JSONResponse:
    reg = _reg(request)
    entry = reg.production_entry() if reg else None
    return JSONResponse(content={"production": entry})


@router.get("/{vid}/lineage")
async def lineage(vid: str, request: Request) -> JSONResponse:
    reg = _reg(request)
    if not reg:
        return _unavailable()
    if reg.get(vid) is None:
        return JSONResponse(status_code=404, content={"error": "not_found"})
    return JSONResponse(content={"lineage": reg.lineage(vid)})


@router.get("/{vid}/compare")
async def compare(vid: str, request: Request) -> JSONResponse:
    reg = _reg(request)
    if not reg:
        return _unavailable()
    if reg.get(vid) is None:
        return JSONResponse(status_code=404, content={"error": "not_found"})
    return JSONResponse(content={"comparison": reg.regression_vs_production(vid)})


@router.post("/{vid}/promote")
async def promote_version(vid: str, request: Request) -> JSONResponse:
    reg = _reg(request)
    if not reg:
        return _unavailable()
    body = await _body(request)
    stage = (body.get("stage") or "").strip()
    try:
        entry = reg.promote(vid, stage, actor=str(body.get("actor") or ""), force=body.get("force") is True,
                            reason=str(body.get("reason") or ""))
    except RegistryError as e:
        return _err(e)
    except ValueError as e:
        return JSONResponse(status_code=400, content={"error": str(e)})
    if entry is None:
        return JSONResponse(status_code=404, content={"error": "Versión no encontrada", "error_key": "err.not_found"})
    return JSONResponse(content=entry)


@router.post("/{vid}/request-approval")
async def request_approval(vid: str, request: Request) -> JSONResponse:
    reg = _reg(request)
    if not reg:
        return _unavailable()
    body = await _body(request)
    try:
        return JSONResponse(content=reg.request_promotion(vid, str(body.get("actor") or ""), str(body.get("reason") or "")))
    except RegistryError as e:
        return _err(e)


@router.post("/{vid}/approve")
async def approve(vid: str, request: Request) -> JSONResponse:
    reg = _reg(request)
    if not reg:
        return _unavailable()
    body = await _body(request)
    try:
        return JSONResponse(content=reg.approve(vid, str(body.get("approver") or ""), body.get("approve") is not False,
                                                str(body.get("reason") or "")))
    except RegistryError as e:
        return _err(e)


@router.delete("/{vid}")
async def delete_version(vid: str, request: Request) -> JSONResponse:
    reg = _reg(request)
    if not reg:
        return _unavailable()
    ok = reg.delete(vid)
    return JSONResponse(content={"success": ok})
