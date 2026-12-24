"""routes/power.py — UX-012: «Configuración de LLM». Qué modelo ocupa cada nivel de Potencia, con restricción de tier.

GET  /api/power/levels/{specialist_id}           → niveles, tiers permitidos y candidatos (instalados) con `ok`/`reason`
PUT  /api/power/levels/{specialist_id}/{level}   body {"model": "..."} → 200, o 422 {"reason": "tier"|"memory"|...}
DELETE /api/power/levels/{specialist_id}/{level} → vuelve a la asignación automática de ese nivel
GET  /api/power/pack                             → {"show": bool, "missing": [niveles sin modelo de un tier permitido]}

La regla vive en `core/power_tiers.py` (config/power_tiers.yaml). El tier de un modelo es el del catálogo
(`classify_tier` por parámetros y VRAM). Las asignaciones manuales se guardan en `power_levels.json` junto a los datos y se
marcan como manuales en el registro, así la auto-asignación (que respeta lo manual mientras siga instalado) no las pisa.
"""
from __future__ import annotations

import json
import threading
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.core import power_tiers as pt

router = APIRouter()
_LOCK = threading.Lock()
MEM_MARGEN = 0.85        # misma holgura que /api/models/levels ("available")


def _archivo(request: Request) -> Path:
    db = getattr(getattr(request.app.state, "settings", None), "memory_db_path", "data/memory.db")
    return Path(db).parent / "power_levels.json"


def _leer(p: Path) -> dict:
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:                                          # noqa: BLE001
        return {}


def _guardar(p: Path, d: dict) -> None:
    from app.platform_support.fsutil import atomic_write_json          # CORE-04: escritura atómica con fsync y bloqueo, como el resto
    p.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(p, d, ensure_ascii=False, indent=1, sort_keys=True)


def _vram_total(request: Request) -> float | None:
    hw = getattr(request.app.state, "hardware", None)
    v = getattr(hw, "total_vram_gb", None)
    return float(v) if v else None


def describir(registry, model: str) -> dict:
    """Tier, parámetros, VRAM estimada y capacidades de un modelo instalado (sin red)."""
    from app.models.catalog import classify_tier
    params = float(registry._estimate_params_b(model) or 0)
    caps = ["tools"] if registry._uses_tools(model) else []
    return {"model": model, "params_b": params, "vram_required_gb": registry.model_need_gb(model),
            "tier": int(classify_tier(params)), "caps": caps}


def veredicto(level: str, info: dict, vram_total: float | None, table=None) -> pt.Verdict:
    return pt.check(level, info["tier"], caps=tuple(info["caps"]), vram_required_gb=info["vram_required_gb"] or None,
                    vram_free_gb=(vram_total * MEM_MARGEN) if vram_total else None, table=table)


def _instalados(registry) -> list[str]:
    av = sorted(getattr(registry, "_available_models", set()) or set())
    return [m for m in av if not registry.is_non_chat_model(m)]


def aplicar(registry, spec_id: str, level: str, info: dict) -> None:
    from app.models.schemas import ModelTiers
    tiers = registry._tiers.get(spec_id) or ModelTiers()
    setattr(tiers, level, registry.build_level(level, info["model"], registry._MANUAL_DESC))
    registry._tiers[spec_id] = tiers


def restaurar(app) -> int:
    """Al arrancar: vuelve a poner las asignaciones manuales guardadas que siguen siendo válidas. Devuelve cuántas."""
    reg = getattr(app.state, "registry", None)
    if reg is None:
        return 0
    class _R:                                                   # noqa: N801 — Request mínima para reutilizar _archivo
        pass
    r = _R()
    r.app = app
    n = 0
    for spec, niveles in _leer(_archivo(r)).items():
        for lv, model in (niveles or {}).items():
            try:
                info = describir(reg, model)
                if pt.check(lv, info["tier"]).ok:
                    aplicar(reg, spec, lv, info)
                    n += 1
            except Exception:                                  # noqa: BLE001 — una entrada rota no impide arrancar
                continue
    return n


def _spec_o_404(request: Request, spec_id: str):
    reg = request.app.state.registry
    try:
        reg.get_by_id(spec_id)
    except ValueError as exc:
        return reg, JSONResponse(status_code=404, content={"error": str(exc)})
    return reg, None


@router.get("/levels/{specialist_id}")
async def niveles(specialist_id: str, request: Request) -> JSONResponse:
    reg, err = _spec_o_404(request, specialist_id)
    if err:
        return err
    tabla = pt.load()
    vt = _vram_total(request)
    infos = [describir(reg, m) for m in _instalados(reg)]
    manual = _leer(_archivo(request)).get(specialist_id, {})
    tiers = reg.get_tiers(specialist_id)
    out = {}
    for lv in pt.LEVELS:
        actual = getattr(tiers, lv, None) if tiers else None
        cands = []
        for i in infos:
            v = veredicto(lv, i, vt, tabla)
            cands.append({**i, "ok": v.ok, "reason": v.reason})
        out[lv] = {"allowed_tiers": tabla[lv], "model": getattr(actual, "model_name", None),
                   "manual": lv in manual, "candidates": [c for c in cands if c["ok"]],
                   "rejected": [c for c in cands if not c["ok"]]}
    return JSONResponse({"specialist_id": specialist_id, "vram_total_gb": vt, "levels": out})


@router.put("/levels/{specialist_id}/{level}")
async def asignar(specialist_id: str, level: str, request: Request) -> JSONResponse:
    reg, err = _spec_o_404(request, specialist_id)
    if err:
        return err
    if level not in pt.LEVELS:
        return JSONResponse(status_code=422, content={"error": "nivel desconocido", "reason": "level"})
    try:
        body = await request.json()
    except Exception:                                          # noqa: BLE001
        body = {}
    model = str((body or {}).get("model") or "").strip()
    if not model:
        return JSONResponse(status_code=422, content={"error": "falta model", "reason": "model"})
    if model not in _instalados(reg):
        return JSONResponse(status_code=422, content={"error": f"{model} no está instalado", "reason": "not_installed"})
    info = describir(reg, model)
    v = veredicto(level, info, _vram_total(request))
    if not v.ok:
        return JSONResponse(status_code=422, content={"error": f"{model} (T{info['tier']}) no puede ocupar el nivel {level}",
                                                      "reason": v.reason, "tier": info["tier"],
                                                      "allowed_tiers": pt.load()[level]})
    with _LOCK:
        p = _archivo(request)
        d = _leer(p)
        d.setdefault(specialist_id, {})[level] = model
        _guardar(p, d)
        aplicar(reg, specialist_id, level, info)
        reg._auto_assign_tiers()                               # los niveles automáticos dejan libre el modelo recién fijado
    return JSONResponse({"ok": True, "specialist_id": specialist_id, "level": level, **info})


@router.delete("/levels/{specialist_id}/{level}")
async def automatico(specialist_id: str, level: str, request: Request) -> JSONResponse:
    reg, err = _spec_o_404(request, specialist_id)
    if err:
        return err
    if level not in pt.LEVELS:
        return JSONResponse(status_code=422, content={"error": "nivel desconocido", "reason": "level"})
    with _LOCK:
        p = _archivo(request)
        d = _leer(p)
        (d.get(specialist_id) or {}).pop(level, None)
        _guardar(p, d)
        tiers = reg.get_tiers(specialist_id)
        if tiers is not None:
            setattr(tiers, level, None)
        try:
            reg._auto_assign_tiers()
        except Exception:                                      # noqa: BLE001
            pass
    return JSONResponse({"ok": True, "specialist_id": specialist_id, "level": level, "manual": False})


@router.get("/pack")
async def pack(request: Request) -> JSONResponse:
    """UX-012 regla 4: el pack recomendado solo se ofrece si falta algún nivel por cubrir con un modelo de tier permitido."""
    reg = request.app.state.registry
    tabla = pt.load()
    vt = _vram_total(request)
    infos = [describir(reg, m) for m in _instalados(reg)]
    hw_max = int(getattr(getattr(request.app.state, "hardware", None), "max_tier", 4) or 4)
    alcanzables = [lv for lv in pt.LEVELS if min(tabla[lv]) <= hw_max]      # un nivel que tu equipo no puede mover no cuenta
    faltan = [lv for lv in alcanzables if not any(veredicto(lv, i, vt, tabla).ok for i in infos)]
    return JSONResponse({"show": bool(faltan), "missing": faltan})


# ── NEW-49: perfil de huella mínima ──
@router.get("/footprint")
async def footprint_get() -> JSONResponse:
    """NEW-49: perfil activo, qué se pierde con el mínimo, qué NO cambia (seguridad) y mediciones reales por perfil."""
    from app.platform_support import footprint
    return JSONResponse(footprint.status())


@router.put("/footprint")
async def footprint_put(request: Request) -> JSONResponse:
    """NEW-49: {profile: full|minimal}. Se aplica en el siguiente arranque; volver a `full` es este mismo cambio."""
    from app.platform_support import footprint
    try:
        body = await request.json()
    except ValueError:
        body = {}
    try:
        return JSONResponse(footprint.set_profile(str((body or {}).get("profile") or "")))
    except ValueError:
        return JSONResponse(status_code=400, content={"error": "bad_profile", "error_key": "err.footprint_bad_profile"})
