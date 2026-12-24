"""/api/routing — explicar la decisión del router (P25/P34) y feedback para aprender (P35)."""
from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

router = APIRouter(prefix="/api/routing", tags=["Routing"])


@router.get("/explain")
async def explain(q: str = "", images: int = 0, tools: bool = False) -> JSONResponse:
    """«¿Por qué este modelo?»: señales, receta ganadora, rutas que coinciden, restricciones duras y nivel resultante."""
    from app.core.routing import policy, recipes, route, signals
    from app.core.routing.features import extract
    cfg = policy.load()
    sig = await signals.evaluate({"prompt": q, "images": [0] * images})
    recs, avisos_r = recipes.load()
    receta = recipes.pick(sig, recs)
    f = extract(q, images=images, needs_tools=tools)
    rutas_ok, avisos = policy.valid_routes(cfg)
    dec, _f, trazas = route(q, images=images, needs_tools=tools, cfg=cfg)
    from app.core.strategies import choose                       # P11: estrategia de bucle según nivel y tarea
    try:
        from app.config import settings as _st
        from app.platform_support.flags import get_value
        from app.core.strategies import ESTRATEGIAS
        forzada = get_value(_st, "andromeda_strategy", ("auto",) + ESTRATEGIAS)
    except Exception:                                            # noqa: BLE001
        forzada = None
    tarea = f.task
    return JSONResponse({
        "level": dec.level, "strategy": choose(dec.level, tarea, None if forzada in (None, "auto") else forzada), "score": dec.score, "reason": dec.reason, "v2_activo": bool(cfg.get("v2")),
        "signals": {k: {"value": v.value, "confidence": v.confidence} for k, v in sig.items()},
        "recipe": receta, "routes_matched": [r.get("name") for r in policy.match_routes(q, f, cfg)],
        "hard_requirements": {"vision": f.has_image, "tools": f.needs_tools, "tokens": f.tokens},
        "warnings": avisos + avisos_r, "trazas": trazas})


@router.post("/feedback")
async def feedback(request: Request) -> JSONResponse:
    from app.core.routing import feedback as fb
    b = await request.json()
    ev = fb.record(request_id=str(b.get("request_id") or ""), prompt=str(b.get("prompt") or ""), level=str(b.get("level") or "mid"),
                   score=float(b.get("score") or 0), features=b.get("features") or {}, override=b.get("override"),
                   thumbs=b.get("thumbs"), retry=bool(b.get("retry")), escalated=bool(b.get("escalated")),
                   tool_error=bool(b.get("tool_error")), incognito=bool(b.get("incognito")))
    return JSONResponse({"saved": ev is not None})


@router.get("/feedback")
async def feedback_summary() -> JSONResponse:
    """«Por qué cambié de nivel»: ejemplos anónimos (sin texto del prompt)."""
    from app.core.routing import feedback as fb
    evs = fb.events()
    cambios = [e for e in evs if e.get("override") and e["override"] != e["level"]]
    return JSONResponse({"events": len(evs), "overrides": len(cambios), "examples": cambios[-10:],
                         "min_for_tuning": fb.MIN_EVENTS})


@router.delete("/feedback")
async def feedback_clear() -> JSONResponse:
    from app.core.routing import feedback as fb
    return JSONResponse({"deleted": fb.clear()})
