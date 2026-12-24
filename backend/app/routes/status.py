"""Panel «Estado»: lo que hace falta para entender por qué algo va lento o falla (§4.13). Sólo lectura, sin contenido ni claves."""
from __future__ import annotations

import os
import shutil
from pathlib import Path

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.data import backup as bk
from app.providers import ollama_compat as oc
from app.ollama_resolver import ollama_url as _ollama_url

router = APIRouter(prefix="/api/status", tags=["Status"])


def _size(p: Path) -> int:
    try:
        return sum(f.stat().st_size for f in (p, Path(str(p) + "-wal")) if f.exists())
    except OSError:
        return 0


@router.get("")
async def status(request: Request) -> JSONResponse:
    st = request.app.state
    base = bk.data_dir(request.app)
    url = _ollama_url(st.settings)
    version = await oc.fetch_version(url)
    out: dict = {"ollama": {"url_ok": version is not None, **oc.assess(version)}}
    loaded, _ps = [], []
    try:
        async with httpx.AsyncClient(timeout=3, trust_env=False) as c:
            r = await c.get(f"{url.rstrip('/')}/api/ps")
            if r.status_code == 200:
                _ps = r.json().get("models", [])
                loaded = [{"model": m.get("name"), "size": m.get("size"), "size_vram": m.get("size_vram"), "context_length": m.get("context_length")}
                          for m in _ps]
    except Exception:                                    # noqa: BLE001
        pass
    out["loaded_models"] = loaded
    out["kv_cache_type"] = os.environ.get("OLLAMA_KV_CACHE_TYPE") or os.environ.get("ANDROMEDA_OLLAMA_KV_CACHE_TYPE") or "f16 (por defecto)"
    # NEW-120: contexto/KV/keep-alive REALES del modelo cargado frente a lo que pide Andromeda (solo aviso y propuesta)
    try:
        from app.core import ollama_profile
        from app.providers.inference_tuning import current_hardware, options_from_hardware
        pedido = options_from_hardware({}, current_hardware()).get("num_ctx")
        out["ollama_profile"] = ollama_profile.assess(
            _ps, model=getattr(st, "active_model", None) or (getattr(st.settings, "default_model", None) if hasattr(st, "settings") else None),
            requested_ctx=pedido, mode="agent",
            kv_cache_type=os.environ.get("OLLAMA_KV_CACHE_TYPE") or os.environ.get("ANDROMEDA_OLLAMA_KV_CACHE_TYPE"),
            flash_attention=os.environ.get("OLLAMA_FLASH_ATTENTION"))
    except Exception:                                    # noqa: BLE001 — el aviso nunca rompe el panel
        out["ollama_profile"] = None
    try:
        du = shutil.disk_usage(base if base.exists() else base.parent)
        out["disk"] = {"free_gb": round(du.free / 1e9, 1), "total_gb": round(du.total / 1e9, 1),
                       "low": du.free < 10 * 1024**3}
    except OSError:
        out["disk"] = None
    try:
        import psutil
        vm = psutil.virtual_memory()
        out["memory"] = {"free_gb": round(vm.available / 1e9, 1), "total_gb": round(vm.total / 1e9, 1)}
    except Exception:                                    # noqa: BLE001
        out["memory"] = None
    try:
        import platform as _pf
        hw = getattr(st, "hardware", None)
        ram = (out.get("memory") or {}).get("total_gb") if isinstance(out.get("memory"), dict) else None
        out["accel"] = oc.accel_advice(_pf.system(), _pf.machine(), ram, loaded and [{"name": m["model"], "size": m.get("size") or 0, "size_vram": m.get("size_vram") or 0} for m in loaded],
                                       version, [g.get("name", "") for g in (getattr(hw, "gpus", None) or []) if isinstance(g, dict)])
    except Exception:                                    # noqa: BLE001 — el aviso nunca rompe el panel
        out["accel"] = None
    out["databases"] = {n: round(_size(base / n) / 1e6, 2) for n in ("memory.db", "chats.db", "traces.db")}
    last = bk.last_backup(request.app)
    out["last_backup"] = last
    out["backup_note"] = "Sin copia reciente: usa «Exportar todo»." if not last else None
    return JSONResponse(content=out)
