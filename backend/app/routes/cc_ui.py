"""routes/cc_ui.py — /api/cc/*: lo que C4 expone a la interfaz (CC-16, CC-17, CC-27, CC-28). Sin red, sin ejecutar nada de lo guardado.

  GET  /api/cc/styles?folder=<id>              estilos en archivo (usuario y proyecto), válidos y rechazados con motivo   (CC-16)
  GET/PUT/DELETE /api/cc/keybindings           `keybindings.json` de la persona                                           (CC-27)
  GET/PUT /api/cc/statusline                   segmentos de la línea de estado (lista blanca)                             (CC-17)
  GET  /api/cc/usage?range=24h                 uso por componente (herramientas, MCP, skills, subagentes, modelos)        (CC-17)
  POST /api/cc/worktree-include/{preview|apply|cleanup}  `.worktreeinclude` hacia un worktree creado por Andromeda       (CC-28)
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from fastapi import APIRouter, Body, HTTPException, Query
from fastapi.responses import JSONResponse

from app.core import keybindings as kb
from app.platform_support import paths as _paths
from app.core import statusline as sl
from app.skills import styles as st
from app.core import worktree_include as wi

router = APIRouter(prefix="/api/cc", tags=["CC-UI"])
RANGES = {"1h": 3600, "24h": 86400, "7d": 7 * 86400, "30d": 30 * 86400}


def _data() -> Path:
    return _paths.data_dir()


# ── CC-16 ─────────────────────────────────────────────────────────────────────────────────────────────────────────────
@router.get("/styles")
async def styles(folder: str | None = Query(None)) -> JSONResponse:
    proj = None
    if folder:
        from app.routes.code import _root
        proj = _root(folder)
    rows = [{k: v for k, v in x.items() if k != "directive"} | {"chars": len(x.get("directive") or ""), "preview": (x.get("directive") or "")[:120]}
            for x in st.list_file_styles(project_dir=proj)]
    return JSONResponse({"styles": rows, "max_bytes": st.FILE_MAX_BYTES})


# ── CC-27 ─────────────────────────────────────────────────────────────────────────────────────────────────────────────
@router.get("/keybindings")
async def get_keybindings() -> JSONResponse:
    return JSONResponse(kb.load(_data()))


@router.put("/keybindings")
async def put_keybindings(body: dict = Body(...)) -> JSONResponse:
    if len(json.dumps(body)) > kb.MAX_BYTES:
        raise HTTPException(413, "perfil demasiado grande")
    return JSONResponse(kb.save(_data(), body.get("profile", body)))


@router.delete("/keybindings")
async def reset_keybindings() -> JSONResponse:
    return JSONResponse({"reset": kb.reset(_data())})


# ── CC-17 ─────────────────────────────────────────────────────────────────────────────────────────────────────────────
@router.get("/statusline")
async def get_statusline() -> JSONResponse:
    return JSONResponse({**sl.load_config(_data()), "available": list(sl.SEGMENTS)})


@router.put("/statusline")
async def put_statusline(body: dict = Body(...)) -> JSONResponse:
    return JSONResponse({**sl.save_config(_data(), body), "available": list(sl.SEGMENTS)})


@router.get("/usage")
async def usage(range: str = Query("24h")) -> JSONResponse:
    if range not in RANGES:
        raise HTTPException(422, f"rango no válido: {range} (usa {', '.join(RANGES)})")
    d = _data()
    try:
        su = json.loads((d / "skill_usage.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        su = None
    rss = None
    try:
        import psutil
        rss = int(psutil.Process().memory_info().rss)
    except Exception:                                               # noqa: BLE001 — sin psutil: no se mide, se dice None
        pass
    return JSONResponse({**sl.breakdown(d / "agent_spans.db", su, since=time.time() - RANGES[range], process_rss=rss), "range": range})


# ── CC-28 ─────────────────────────────────────────────────────────────────────────────────────────────────────────────
def _pair(body: dict) -> tuple[Path, Path, str]:
    """(origen, worktree, id del worktree). El worktree debe ser hijo registrado del origen: nada de rutas libres."""
    from app.routes.code import _root, registry
    fid, wid = str(body.get("folder") or ""), str(body.get("worktree") or "")
    if not fid or not wid:
        raise HTTPException(400, "indica folder y worktree")
    if registry().parent_of(wid) != fid:
        raise HTTPException(400, "ese worktree no se creó desde esa carpeta")
    return _root(fid), _root(wid), wid


@router.post("/worktree-include/preview")
async def wt_preview(body: dict = Body(...)) -> JSONResponse:
    src, dst, _ = _pair(body)
    try:
        return JSONResponse(wi.plan(src, dst))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/worktree-include/apply")
async def wt_apply(body: dict = Body(...)) -> JSONResponse:
    if body.get("confirm") is not True:
        raise HTTPException(400, "falta la confirmación expresa")
    src, dst, _ = _pair(body)
    try:
        return JSONResponse(wi.apply(src, dst, str(body.get("fingerprint") or ""), _data() / "worktree_include"))
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/worktree-include/cleanup")
async def wt_cleanup(body: dict = Body(...)) -> JSONResponse:
    src, dst, _ = _pair(body)
    return JSONResponse(wi.cleanup(dst, _data() / "worktree_include", body.get("confirm") is True, src=src))
