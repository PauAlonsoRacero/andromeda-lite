"""Panel «Sistema»: información estática, muestras en vivo (SSE) y avisos. Solo mide mientras alguien lo pide; sin privilegios; sin drivers."""
from __future__ import annotations

import asyncio
import json
import os
import time

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse

from app.providers import ollama_compat as oc
from app.hardware import sysmon as sm
from app.ollama_resolver import ollama_url as _ollama_url

router = APIRouter(prefix="/api/system", tags=["System"])
MAX_STREAMS = 4
_streams = 0
_loaded_cache: tuple[float, list] = (0.0, [])
_loaded_cache_state = {"reachable": False}


def _ext_port(raw) -> int | None:
    try:
        p = int(raw)
    except (TypeError, ValueError):
        return None
    return p if 1024 <= p <= 65535 else None


async def _loaded_models(request: Request) -> list[dict]:
    """Modelos cargados en Ollama (/api/ps), con una caché de 3 s para que varias pestañas no multipliquen las consultas."""
    global _loaded_cache
    if time.monotonic() - _loaded_cache[0] < 3.0:
        return _loaded_cache[1]
    url = _ollama_url(request.app.state.settings)
    out: list[dict] = []
    reachable = False
    try:
        async with httpx.AsyncClient(timeout=2, trust_env=False) as c:
            r = await c.get(f"{url}/api/ps")
        if r.status_code == 200:
            reachable = True
            for m in r.json().get("models", []):
                size, vram = int(m.get("size") or 0), int(m.get("size_vram") or 0)
                out.append({"model": m.get("name"), "size": size, "vram": vram, "gpu_pct": round(vram / size * 100) if size else None,
                            "context": m.get("context_length")})
    except Exception:                                    # noqa: BLE001
        pass
    _loaded_cache = (time.monotonic(), out if reachable else [])
    _loaded_cache_state["reachable"] = reachable
    return out


async def _take(request: Request, ext_port: int | None) -> dict:
    extra, ext_err = [], None
    if ext_port:
        extra, ext_err = await asyncio.to_thread(sm.read_external, ext_port)
    s = await asyncio.to_thread(sm.SAMPLER.sample, extra_temps=extra)
    s["alerts"] = sm.alerts(s)
    s["external"] = {"port": ext_port, "error": ext_err} if ext_port else None
    return s


@router.get("/info")
async def info(request: Request) -> JSONResponse:
    st = request.app.state
    ver = await oc.fetch_version(_ollama_url(st.settings))
    d = await asyncio.to_thread(sm.static_info, getattr(st, "hardware", None), ver)
    d["app_version"] = getattr(st.settings, "app_version", None)
    try:                                                   # Fase 16.1: aviso de aceleración (nunca afirma el backend)
        import platform as _pf
        ram = ((d.get("ram") or {}).get("total_gb") if isinstance(d.get("ram"), dict) else None) or d.get("ram_total_gb")
        hw = getattr(st, "hardware", None)
        d["accel"] = oc.accel_advice(_pf.system(), _pf.machine(), float(ram) if ram else None, None, ver,
                                     [g.get("name", "") for g in (getattr(hw, "gpus", None) or []) if isinstance(g, dict)])
    except Exception:                                      # noqa: BLE001
        d["accel"] = None
    return JSONResponse(d)


@router.get("/sample")
async def sample(request: Request, ext_port: int | None = None) -> JSONResponse:
    s = await _take(request, _ext_port(ext_port))
    models = await _loaded_models(request)
    return JSONResponse({"sample": s, "ollama": {"reachable": _loaded_cache_state["reachable"], "models": models}})


@router.get("/stream")
async def stream(request: Request, interval: float = 1.0, ext_port: int | None = None) -> StreamingResponse:
    """SSE: una muestra por intervalo (0,5–5 s) mientras el cliente siga conectado. Al cerrarse el panel se cierra la conexión y no queda nada midiendo."""
    global _streams
    if _streams >= MAX_STREAMS:
        raise HTTPException(429, "demasiados paneles abiertos")
    iv = min(5.0, max(0.5, float(interval)))
    port = _ext_port(ext_port)

    async def gen():
        global _streams
        _streams += 1
        n = 0
        try:
            yield "retry: 3000\n\n"
            while not await request.is_disconnected():
                s = await _take(request, port)
                models = await _loaded_models(request) if n % 3 == 0 else None
                payload = {"sample": s}
                if models is not None:
                    payload["ollama"] = {"reachable": _loaded_cache_state["reachable"], "models": models}
                yield f"data: {json.dumps(payload, separators=(',', ':'))}\n\n"
                n += 1
                await asyncio.sleep(iv)
        finally:
            _streams -= 1

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@router.get("/processes")
async def processes() -> JSONResponse:
    """Solo los procesos de Andromeda y de Ollama (los nombres de procesos son datos personales: el resto no se lista)."""
    def go():
        ps = sm._psutil()
        me = ps.Process(os.getpid())
        hijos = me.children(recursive=True)
        mios = {me.pid} | {h.pid for h in hijos}             # una sola vez: antes children(recursive=True) se recalculaba por proceso
        procs = [me] + hijos
        ya = {p.pid for p in procs}
        for p in ps.process_iter(["name"]):
            try:
                if "ollama" in (p.info.get("name") or "").lower() and p.pid not in ya:
                    procs.append(p)
            except Exception:                            # noqa: BLE001
                continue
        out = []
        for p in procs:
            try:
                with p.oneshot():
                    out.append({"name": p.name()[:40], "pid": p.pid, "rss": p.memory_info().rss, "cpu": p.cpu_percent(interval=None),
                                "mine": p.pid in mios})
            except Exception:                            # noqa: BLE001
                continue
        return out
    return JSONResponse({"processes": await asyncio.to_thread(go)})


@router.get("/support-info")
async def support_info(request: Request) -> JSONResponse:
    st = request.app.state
    ver = await oc.fetch_version(_ollama_url(st.settings))
    d = await asyncio.to_thread(sm.static_info, getattr(st, "hardware", None), ver)
    d["app_version"] = getattr(st.settings, "app_version", None)
    return JSONResponse({"text": sm.support_text(d)})


@router.post("/external-test")
async def external_test(request: Request) -> JSONResponse:
    body = await request.json()
    port = _ext_port((body or {}).get("port"))
    if port is None:
        raise HTTPException(400, "puerto no válido (1024–65535)")
    temps, err = await asyncio.to_thread(sm.read_external, port)
    return JSONResponse({"ok": err is None, "error": err, "temps": temps[:6]})
