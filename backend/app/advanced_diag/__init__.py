"""ADV-DIAG · «Diagnóstico avanzado» (temporal, versión de pruebas 1.2). Se quita con scripts/remove_advanced_diagnostics.sh.

Corre dentro del proceso de Lite: lee sus datos directamente (uso real del agente, calidad 👍/👎, eventos de diagnóstico, prueba
automática, Ollama) y usa el núcleo de Andromeda Developer solo para lo que Lite no mide: pruebas de modelos y pruebas de la propia API.
No hay servidor aparte, ni proxy, ni URL que configurar. Todas las rutas exigen el token de sesión de Lite.

Rutas (/api/advdiag):  state · status · usage · models · tests · tests/{id} · tests/{id}/cancel · app-tests · findings ·
findings/{id}/state · report
Datos: <carpeta de datos de Lite>/advanced_diag/ (adev.db, state.json). Nunca prompts, respuestas ni contenido de archivos.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import platform
import re
import threading
import time
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from starlette.concurrency import run_in_threadpool

log = logging.getLogger("andromeda.advdiag")
router = APIRouter(prefix="/api/advdiag", tags=["Diagnostics"])

RANGES = {"24h": 86400, "7d": 7 * 86400, "30d": 30 * 86400, "all": 3650 * 86400}
STATES = ("NUEVO", "CONFIRMADO", "DESCARTADO", "RESUELTO")
SWEEP_REPS = (1, 20)
BLOCK_S = (2.0, 20.0)
_TERMINAL = ("COMPLETED", "CANCELLED", "FAILED")


class _Runtime:
    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.store = None
        self.bench = None
        self.obs = None
        self.started = 0.0
        self.app = None                          # app de Lite (para las pruebas de extremo a extremo)
        self.lite_url = ""
        self.loop = None


_RT = _Runtime()


# ── utilidades ───────────────────────────────────────────────────────────────────────────────────────────────────────────
def _dir() -> Path:
    from app.platform_support import paths
    d = paths.data_dir() / "advanced_diag"
    d.mkdir(parents=True, exist_ok=True)
    if os.name == "posix":
        os.chmod(d, 0o700)
    return d


def _load_state() -> dict:
    try:
        return json.loads((_dir() / "state.json").read_text("utf-8"))
    except (OSError, ValueError):
        return {"enabled": False}


def _save_state(enabled: bool) -> None:
    from app.platform_support.fsutil import atomic_write_json
    atomic_write_json(_dir() / "state.json", {"enabled": bool(enabled), "ts": time.time()}, mode=0o600)


def _authed(request: Request) -> bool:
    """Todas las rutas exigen el token de sesión de Lite, también las lecturas y también en modo servidor."""
    exp = getattr(request.app.state, "session_token", None) or ""
    sent = request.headers.get("x-andromeda-token", "") or request.cookies.get("andromeda_t", "")
    return bool(exp) and bool(sent) and hmac.compare_digest(sent.encode(), exp.encode())


def _deny() -> JSONResponse:
    return JSONResponse({"error": "Token de sesión ausente o inválido."}, 403)


def _off() -> JSONResponse:
    return JSONResponse({"error": "El diagnóstico avanzado está desactivado."}, 409)


def _ollama_url() -> str:
    from app.ollama_resolver import ollama_url
    try:
        from app.config import settings
        return ollama_url(settings)
    except Exception:  # noqa: BLE001
        return ollama_url()


def _own_url(request: Request | None) -> str:
    port = os.environ.get("ANDROMEDA_PORT") or (request.url.port if request is not None else None) or 8771
    return f"http://127.0.0.1:{int(port)}"


def _lite_version() -> str:
    try:
        from app.config import settings
        return str(getattr(settings, "app_version", "") or "")
    except Exception:  # noqa: BLE001
        return ""


# ── ciclo de vida ────────────────────────────────────────────────────────────────────────────────────────────────────────
def start(lite_url: str, internal_token: str = "") -> None:
    with _RT.lock:
        if _RT.store is not None:
            return
        from .core import observatory as dev_obs
        from .core.observatory import Observatory
        from .core.store import Store
        dev_obs.EXTRA_GET_HEADERS.clear()
        if internal_token:                       # solo GET a esta misma Lite; nunca se usa para escribir
            dev_obs.EXTRA_GET_HEADERS["X-Andromeda-Internal"] = internal_token
        store = Store(_dir() / "adev.db")
        obs = Observatory(store)
        cfg = {"lite_url": lite_url, "ollama_url": _ollama_url(), "interval_s": 10}
        from app.platform_support import paths
        lp = paths.data_dir() / "andromeda.log"
        if lp.is_file() and not lp.is_symlink():
            cfg["lite_log_path"] = str(lp)
        obs.set_config(cfg)
        obs.start()
        from .bench import Bench
        _RT.lite_url, _RT.loop = lite_url, _main_loop()
        _RT.store, _RT.bench, _RT.obs, _RT.started = store, Bench(_dir() / "bench.db", _ollama_url, loop=_RT.loop, lite=_lite_client), obs, time.time()
        dev_obs.BENCH_ACTIVE = lambda: bool(_RT.bench and _RT.bench.running())


def _lite_client():
    """Canalización real de Lite para las baterías «Andromeda». None si aún no se conoce la app."""
    app = _RT.app
    if app is None:
        return None
    from .lite_client import LiteChat
    return LiteChat(_RT.lite_url, getattr(app.state, "session_token", "") or "", app=app, loop=_RT.loop)


def _main_loop():
    """Bucle de Lite: el banco (en su hilo) pide ahí el turno de generación de un solo LLM (single_model.generation_slot)."""
    import asyncio
    try:
        return asyncio.get_running_loop()
    except RuntimeError:
        return None


def shutdown() -> None:
    with _RT.lock:
        if _RT.store is None:
            return
        try:
            _RT.obs.cancel_probes()
            _RT.obs.stop()
            if _RT.bench.running():
                _RT.bench._cancel.set()
        except Exception:  # noqa: BLE001 — al apagar, lo que se pueda
            pass
        _RT.store = _RT.bench = _RT.obs = None
        try:
            from .core import observatory as dev_obs
            dev_obs.EXTRA_GET_HEADERS.clear()
        except ImportError:
            pass


def startup(app=None) -> None:
    """Desde el arranque de Lite (enganche ADV-DIAG): reanuda si quedó activado."""
    if _load_state().get("enabled"):
        try:
            start(_own_url(None), getattr(getattr(app, "state", None), "internal_token", "") or "")
        except Exception as e:  # noqa: BLE001 — un diagnóstico opcional nunca impide arrancar Lite
            log.warning("Diagnóstico avanzado no disponible: %s", e)


def _ensure(request: Request) -> bool:
    if _RT.store is None and _load_state().get("enabled"):
        start(_own_url(request), getattr(request.app.state, "internal_token", "") or "")
    return _RT.store is not None


def _status_obj() -> dict:
    return {"available": True, "enabled": bool(_load_state().get("enabled")), "running": _RT.store is not None}


@router.get("/state")
async def get_state(request: Request) -> JSONResponse:
    if not _authed(request):
        return _deny()
    await run_in_threadpool(_ensure, request)
    return JSONResponse(_status_obj())


@router.put("/state")
async def put_state(request: Request) -> JSONResponse:
    if not _authed(request):
        return _deny()
    try:
        body = await request.json()
    except ValueError:
        return JSONResponse({"error": "JSON no válido"}, 400)
    if not isinstance(body, dict) or not isinstance(body.get("enabled"), bool):
        return JSONResponse({"error": "enabled debe ser true o false"}, 400)
    _save_state(body["enabled"])
    if body["enabled"]:
        await run_in_threadpool(start, _own_url(request), getattr(request.app.state, "internal_token", "") or "")
    else:
        await run_in_threadpool(shutdown)
    return JSONResponse(_status_obj())


# ── Estado ───────────────────────────────────────────────────────────────────────────────────────────────────────────────
def _ollama_state() -> dict:
    from .core.targets.ollama import Ollama, OllamaError
    try:
        ol = Ollama(_ollama_url())
        loaded = [{"name": m.get("name"), "vram_gb": round((m.get("size_vram") or 0) / 1e9, 1), "size_gb": round((m.get("size") or 0) / 1e9, 1)}
                  for m in (ol.ps() or [])]
        return {"reachable": True, "version": ol.version(), "loaded": loaded}
    except (OllamaError, OSError, ValueError) as e:
        return {"reachable": False, "error": type(e).__name__, "loaded": []}


def _memory() -> dict | None:
    try:
        import psutil
        vm = psutil.virtual_memory()
        return {"total_gb": round(vm.total / 1e9, 1), "used_gb": round((vm.total - vm.available) / 1e9, 1), "pct": round(vm.percent, 1),
                "cpu_pct": psutil.cpu_percent(interval=None)}
    except Exception:  # noqa: BLE001
        return None


def _errors(since_s: int = 86400) -> dict:
    try:
        from app.observability import diagnostics as diag
        evs = diag.get_events(0, level="error")
        cut = time.time() - since_s
        evs = [e for e in evs if float(e.get("ts") or e.get("time") or time.time()) >= cut]
        health503 = sum(1 for e in evs if "/api/health" in str(e.get("event") or "") and "503" in str(e.get("event") or ""))
        evs = [e for e in evs if not ("/api/health" in str(e.get("event") or "") and "503" in str(e.get("event") or ""))]
        by: dict[str, int] = {}
        for e in evs:
            by[e.get("category") or "?"] = by.get(e.get("category") or "?", 0) + 1
        last = [{"category": e.get("category"), "event": str(e.get("event") or "")[:140]} for e in evs[-5:]][::-1]
        return {"available": True, "logging": diag.is_enabled(), "count": len(evs), "by_category": by, "last": last, "health_503": health503}
    except Exception as e:  # noqa: BLE001
        return {"available": False, "reason": type(e).__name__}


def _selftest() -> dict | None:
    try:
        from app.diagnostics.selftest import data_dir as st_dir
        items = sorted(st_dir().glob("prueba-*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        if not items:
            return None
        d = json.loads(items[0].read_text("utf-8"))
        steps = d.get("steps") or d.get("pasos") or []
        ok = sum(1 for s in steps if isinstance(s, dict) and (s.get("ok") is True or s.get("status") in ("ok", "pass", "passed")))
        return {"id": items[0].stem.replace("prueba-", ""), "ts": items[0].stat().st_mtime, "total": len(steps) or None, "ok": ok if steps else None}
    except Exception:  # noqa: BLE001
        return None


def _latency() -> dict:
    from .core import stats
    pts = [p["value"] for p in _RT.obs.series("lite", "health_ms", 900) if p.get("value") is not None] if _RT.obs else []
    if not pts:
        return {"n": 0}
    s = stats.summarize(pts, ci=False)
    return {"n": len(pts), "p50": s["p50"], "p95": s["p95"] if len(pts) >= 20 else None}


def _status(request_app) -> dict:
    started = getattr(request_app.state, "started_at", None)
    return {"ts": time.time(), "lite": {"version": _lite_version(), "uptime_s": (time.time() - started) if isinstance(started, (int, float)) else None,
                                         "os": f"{platform.system()} {platform.machine()}", "api_health_ms": _latency()},
            "ollama": _ollama_state(), "memory": _memory(), "errors_24h": _errors(), "selftest": _selftest(),
            "tests_running": [_RT.bench.live["run_id"]] if _RT.bench and _RT.bench.running() else []}


@router.get("/status")
async def status(request: Request) -> JSONResponse:
    if not _authed(request):
        return _deny()
    if not await run_in_threadpool(_ensure, request):
        return _off()
    return JSONResponse(await run_in_threadpool(_status, request.app))


# ── Uso real ─────────────────────────────────────────────────────────────────────────────────────────────────────────────
def _usage(request_app, rng: str, since: float | None = None) -> dict:
    start = since if since else time.time() - RANGES[rng]
    out: dict = {"range": rng, "range_s": time.time() - start, "since": start}
    try:
        from app.metrics import uso_real as ur
        from app.platform_support.paths import data_dir as _data_dir
        res = ur.resumen(_data_dir() / "agent_spans.db", start, None)
        out.update({"turnos": res.get("turnos", 0), "modelos": res.get("modelos", {}), "senales": ur.hallazgos(res)})
    except Exception as e:  # noqa: BLE001
        out.update({"turnos": None, "modelos": {}, "senales": [], "error": f"uso real no disponible ({type(e).__name__})"})
    try:
        from app.metrics.quality import report as quality_report
        fb = getattr(request_app.state, "feedback_store", None)
        out["calidad"] = quality_report(fb.votes() if fb is not None else [], since=start)
    except Exception as e:  # noqa: BLE001
        out["calidad"] = {"error": type(e).__name__}
    try:                         # 13-dic: el chat normal también (antes solo contaban los turnos del agente: «0 turnos» con la app en uso)
        m = getattr(request_app.state, "metrics", None)
        sm = m.get_summary() if m is not None else {}
        if sm.get("total_requests"):
            out["chat_session"] = {k: sm.get(k) for k in ("total_requests", "success_rate_pct", "degradation_rate_pct", "p50_latency_ms",
                                                          "p95_latency_ms", "avg_ttft_ms", "most_used_specialist")}
    except Exception:  # noqa: BLE001
        pass
    return out


@router.get("/usage")
async def usage(request: Request, range: str = "7d") -> JSONResponse:  # noqa: A002 — nombre público de la consulta
    if not _authed(request):
        return _deny()
    if range not in RANGES:
        return JSONResponse({"error": "rango no válido (24h, 7d o 30d)"}, 400)
    return JSONResponse(await run_in_threadpool(_usage, request.app, range))


# ── Pruebas de modelos ───────────────────────────────────────────────────────────────────────────────────────────────────
@router.get("/models")
async def models(request: Request) -> JSONResponse:
    if not _authed(request):
        return _deny()
    if not await run_in_threadpool(_ensure, request):
        return _off()
    try:
        return JSONResponse(await run_in_threadpool(_RT.bench.models))
    except (OSError, ValueError) as e:
        return JSONResponse({"error": f"Ollama no responde ({type(e).__name__})", "llms": [], "embeds": []}, 200)


@router.post("/tests")
async def create_test(request: Request) -> JSONResponse:
    if not _authed(request):
        return _deny()
    if not await run_in_threadpool(_ensure, request):
        return _off()
    try:
        body = await request.json()
        if not isinstance(body, dict):
            raise ValueError("JSON no válido")
        _RT.app = request.app
        import asyncio
        _RT.loop = asyncio.get_running_loop()         # bucle de Lite: _ensure corre en un hilo y no lo ve
        _RT.bench.loop = _RT.loop                     # turno de un solo LLM compartido con el chat
        srv = request.scope.get("server") or (None, None)     # socket real (no la cabecera Host): el token solo va a este proceso
        if srv[0] in ("127.0.0.1", "::1") and srv[1]:
            _RT.lite_url = f"http://{'[::1]' if srv[0] == '::1' else '127.0.0.1'}:{srv[1]}"
        return JSONResponse(await run_in_threadpool(_RT.bench.start, body), 201)
    except ValueError as e:
        return JSONResponse({"error": str(e)}, 400)
    except OSError as e:
        return JSONResponse({"error": f"Ollama no responde ({type(e).__name__})"}, 503)


@router.get("/tests")
async def list_tests(request: Request) -> JSONResponse:
    if not _authed(request):
        return _deny()
    if not await run_in_threadpool(_ensure, request):
        return _off()
    return JSONResponse({"items": await run_in_threadpool(_RT.bench.list, 30)})


@router.get("/tests/{rid}")
async def test_detail(rid: str, request: Request) -> JSONResponse:
    if not _authed(request):
        return _deny()
    if not await run_in_threadpool(_ensure, request):
        return _off()
    d = await run_in_threadpool(_RT.bench.get, rid[:80])
    if not d:
        return JSONResponse({"error": "prueba no encontrada"}, 404)
    from .findings import from_run, recommendations
    if d["state"] != "RUNNING":
        d["findings"] = from_run(d["id"], d["summary"]) + recommendations(d["id"], d["summary"])
    return JSONResponse(d)


@router.post("/tests/{rid}/cancel")
async def cancel_test(rid: str, request: Request) -> JSONResponse:
    if not _authed(request):
        return _deny()
    if not await run_in_threadpool(_ensure, request):
        return _off()
    try:
        _RT.bench.cancel(rid[:80])
    except KeyError:
        return JSONResponse({"error": "no hay ninguna prueba en marcha con ese identificador"}, 404)
    return JSONResponse({"ok": True})


@router.get("/progress")
async def progress(request: Request) -> JSONResponse:
    """Barato y sin efectos: lo consulta la barra de progreso global junto a Incógnito."""
    if not _authed(request):
        return _deny()
    if _RT.bench is None:
        return JSONResponse({"running": False})
    return JSONResponse(_RT.bench.progress())


# ── Pruebas de la app ────────────────────────────────────────────────────────────────────────────────────────────────────
@router.get("/app-tests")
async def app_tests(request: Request) -> JSONResponse:
    if not _authed(request):
        return _deny()
    if not await run_in_threadpool(_ensure, request):
        return _off()
    p = _RT.obs.active_probe
    return JSONResponse({"sweep": p.get("sweep"), "blocking": p.get("blocking")})


@router.post("/app-tests/{kind}")
async def run_app_test(kind: str, request: Request) -> JSONResponse:
    if not _authed(request):
        return _deny()
    if not await run_in_threadpool(_ensure, request):
        return _off()
    if kind == "sweep":
        return JSONResponse(await run_in_threadpool(_RT.obs.sweep, 5))
    if kind == "blocking":
        return JSONResponse(await run_in_threadpool(_RT.obs.blocking_test, 8.0))
    return JSONResponse({"error": "prueba desconocida"}, 404)


# ── Hallazgos ────────────────────────────────────────────────────────────────────────────────────────────────────────────
PROPOSALS = {
    "tools": "Revisar el esquema y la descripción de las herramientas que fallan con este modelo, o marcarlo como no apto para modo agente.",
    "cancel": "Mirar en qué paso se cancelan los turnos (cascada en Analíticas): suele ser una espera larga sin progreso visible.",
    "llm": "Revisar los errores de Ollama en el registro (memoria, contexto) y el tamaño de contexto que se pide a este modelo.",
    "slow": "Comprobar si el turno lento coincide con carga del modelo en frío o con muchas rondas de herramientas.",
    "quality": "Repetir solo los fallos con más repeticiones y, si se confirman, ajustar el prompt de sistema o no recomendar el modelo para esa utilidad.",
    "robust": "Ver qué entrada rompe al modelo y añadir esa defensa en Lite (recorte, validación o mensaje de error claro).",
    "errors": "Abrir Diagnóstico → Básico, filtrar por la categoría y corregir la causa del error que más se repite.",
}


def _fid(*parts: str) -> str:
    return "d-" + hashlib.sha256("|".join(parts).encode()).hexdigest()[:12]


def _derived_findings(request_app) -> list[dict]:
    out: list[dict] = []
    u = _usage(request_app, "7d")
    sev_map = {"alta": "alta", "media": "media", "baja": "baja"}
    for h in u.get("senales") or []:
        txt = h.get("hallazgo", "")
        kind = "tools" if "herramientas" in txt else "cancel" if "cancela" in txt else "llm" if "llamadas al modelo" in txt else "slow"
        out.append({"id": _fid("usage", h.get("modelo", ""), kind), "source": "uso real (7 d)", "severity": sev_map.get(h.get("sev"), "media"),
                    "title": f"{h.get('modelo')}: {txt}", "evidence": h.get("evidencia", ""), "proposal": PROPOSALS[kind]})
    e = _errors()
    if e.get("health_503"):
        n = e["health_503"]
        out.append({"id": _fid("health503"), "source": "registro de diagnóstico (24 h)", "severity": "media" if n >= 10 else "baja", "area": "estabilidad",
                    "title": f"Lite estuvo en estado degradado {n} veces en 24 h (/api/health → 503)",
                    "evidence": f"{n} respuestas 503 de /api/health; Lite responde 503 cuando un componente no está listo (normalmente Ollama arrancando o sin modelo cargado)",
                    "proposal": "Mirar en Diagnóstico → Básico qué componente marca la salud como degradada y si coincide con el arranque; si ocurre con la app ya en marcha, revisar la conexión con Ollama."})
    if e.get("available"):
        for cat, n in sorted((e.get("by_category") or {}).items(), key=lambda kv: -kv[1])[:3]:
            if n >= 3:
                out.append({"id": _fid("errors", cat), "source": "registro de diagnóstico (24 h)", "severity": "media" if n < 20 else "alta", "area": "estabilidad",
                            "title": f"{n} errores en «{cat}» en las últimas 24 h", "evidence": "; ".join(x["event"] for x in e["last"] if x["category"] == cat)[:300],
                            "proposal": PROPOSALS["errors"]})
    if _RT.bench:
        from .findings import from_run, recommendations
        done = [r for r in _RT.bench.list(10) if r["state"] in ("COMPLETED", "CANCELLED")]
        seen = set()
        for r in done[:5]:                                       # las 5 últimas pruebas; el hallazgo más reciente de cada modelo+tema gana
            d = _RT.bench.get(r["id"])
            for f in from_run(r["id"], d["summary"]) + (recommendations(r["id"], d["summary"]) if r is done[0] else []):
                if f["id"] not in seen:
                    seen.add(f["id"])
                    out.append(f)
    return out


def _findings(request_app) -> list[dict]:
    states = _RT.store.get_setting("advdiag_finding_states", {}) or {}
    items = _derived_findings(request_app)
    for f in _RT.obs.findings():
        ev = f.get("evidence")
        prop = f.get("proposal")
        if isinstance(prop, str) and "Tarea:" in prop:
            m1 = re.search(r"Tarea:\s*(.+?)\n", prop)
            m2 = re.search(r"Criterio de aceptación \(medible\):\s*(.+?)\n", prop)
            prop = (m1.group(1).strip() if m1 else prop[:300]) + (f" Criterio: {m2.group(1).strip()}" if m2 else "")
        if isinstance(ev, dict):
            ev = " · ".join(f"{k}: {v}" for k, v in ev.items())
        items.append({"id": f["id"], "source": "API de Lite", "severity": f.get("severity") or "media", "title": f.get("title"), "area": "API",
                      "evidence": (ev if isinstance(ev, str) else json.dumps(ev, ensure_ascii=False))[:300] if ev else (f.get("detail") or ""),
                      "proposal": (prop.get("text") or prop.get("prompt") or json.dumps(prop, ensure_ascii=False)) if isinstance(prop, dict) else (prop or ""),
                      "state": f.get("state") or "NUEVO"})
    order = {"alta": 0, "media": 1, "baja": 2}
    for it in items:
        it["state"] = states.get(it["id"], it.get("state") or "NUEVO")
    return sorted(items, key=lambda x: (x["state"] in ("DESCARTADO", "RESUELTO"), order.get(x["severity"], 1)))


@router.get("/findings")
async def findings(request: Request) -> JSONResponse:
    if not _authed(request):
        return _deny()
    if not await run_in_threadpool(_ensure, request):
        return _off()
    try:
        await run_in_threadpool(_RT.obs.analyze)
    except Exception:  # noqa: BLE001 — las reglas de la API son un extra
        pass
    return JSONResponse({"items": await run_in_threadpool(_findings, request.app)})


@router.post("/findings/{fid}/state")
async def finding_state(fid: str, request: Request) -> JSONResponse:
    if not _authed(request):
        return _deny()
    if not await run_in_threadpool(_ensure, request):
        return _off()
    try:
        body = await request.json()
    except ValueError:
        body = {}
    st = body.get("state") if isinstance(body, dict) else None
    if st not in STATES or not (0 < len(fid) <= 40):
        return JSONResponse({"error": "estado no válido"}, 400)
    states = _RT.store.get_setting("advdiag_finding_states", {}) or {}
    states[fid] = st
    _RT.store.set_setting("advdiag_finding_states", states)
    return JSONResponse({"ok": True})


# ── Informes ─────────────────────────────────────────────────────────────────────────────────────────────────────────────
from .report import SECTIONS, build_markdown  # noqa: E402


def _reports_dir() -> Path:
    d = _dir() / "reports"
    d.mkdir(exist_ok=True)
    if os.name == "posix":
        os.chmod(d, 0o700)
    return d


def _collect(request_app, sections: list[str], rng: str, run_ids: list[str], since: float | None = None, until: float | None = None) -> dict:
    data: dict = {"generated": time.time(), "sections": sections, "range": rng, "since": since, "until": until}
    if "env" in sections or "errors" in sections:
        data["status"] = _status(request_app)
    if "usage" in sections:
        data["usage"] = _usage(request_app, rng, since)
    if "findings" in sections:
        data["findings"] = _findings(request_app)
    if "tests_llm" in sections or "tests_embed" in sections or "tests_andromeda" in sections:
        from .findings import from_run, recommendations
        runs = []
        for rid in run_ids:
            d = _RT.bench.get(rid)
            if d:
                d["findings"] = from_run(d["id"], d["summary"]) + recommendations(d["id"], d["summary"])
                runs.append(d)
        data["runs"] = runs
        if "findings" in sections:                                  # los hallazgos de las pruebas elegidas siempre entran, aunque no sean de las 5 últimas
            have = {f["id"] for f in data.get("findings") or []}
            states = _RT.store.get_setting("advdiag_finding_states", {}) or {}
            for r in runs:
                for f in r["findings"]:
                    if f["id"] not in have:
                        have.add(f["id"])
                        data["findings"].append({**f, "state": states.get(f["id"], "NUEVO")})
    if "api" in sections:
        p = _RT.obs.active_probe
        data["app_tests"] = {"sweep": p.get("sweep"), "blocking": p.get("blocking")}
    if "lite_config" in sections:
        data["lite_config"] = _lite_config()
    return data


def _lite_config() -> dict:
    """Solo ajustes que influyen en el rendimiento de los modelos; nunca claves, tokens ni rutas."""
    import re as _re
    out = {}
    try:
        from app.config import settings
        dump = settings.model_dump() if hasattr(settings, "model_dump") else vars(settings)
        for k in sorted(dump):
            if _re.search(r"key|token|secret|password|cred|path|dir|url|host", k, _re.I):
                continue
            if _re.search(r"model|ctx|context|keep_alive|tier|embed|temperature|predict|timeout|parallel|thread|gpu", k, _re.I):
                v = dump[k]
                if isinstance(v, (str, int, float, bool)) or v is None:
                    out[k] = v
    except Exception as e:  # noqa: BLE001
        out["error"] = type(e).__name__
    return out


@router.get("/reports")
async def list_reports(request: Request) -> JSONResponse:
    if not _authed(request):
        return _deny()
    if not await run_in_threadpool(_ensure, request):
        return _off()
    items = []
    for f in sorted(_reports_dir().glob("*.json"), reverse=True)[:100]:
        try:
            items.append(json.loads(f.read_text("utf-8")))
        except (OSError, ValueError):
            continue
    runs = [{"id": r["id"], "created": r["created"], "state": r["state"], "config": r["config"], "done": r["done"], "total": r["total"]}
            for r in _RT.bench.list(200) if r["state"] in ("COMPLETED", "CANCELLED", "INTERRUPTED")]
    return JSONResponse({"items": items, "sections": SECTIONS, "runs": runs})


@router.post("/reports")
async def create_report(request: Request) -> JSONResponse:
    if not _authed(request):
        return _deny()
    if not await run_in_threadpool(_ensure, request):
        return _off()
    try:
        body = await request.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        return JSONResponse({"error": "JSON no válido"}, 400)
    if not all(isinstance(body.get(k) or [], list) for k in ("sections", "runs")):
        return JSONResponse({"error": "JSON no válido"}, 400)
    secs = [x for x in body.get("sections") or [] if isinstance(x, str) and x in SECTIONS]
    rng = body.get("range") if isinstance(body.get("range"), str) and body["range"] in RANGES else "7d"
    run_ids = [x for x in body.get("runs") or [] if isinstance(x, str)][:20]
    since = body.get("since") if isinstance(body.get("since"), (int, float)) and body["since"] > 0 else None
    until = body.get("until") if isinstance(body.get("until"), (int, float)) and body["until"] > 0 else None
    note = str(body.get("note") or "")[:1000]
    if not secs:
        return JSONResponse({"error": "elige al menos una sección"}, 400)
    data = await run_in_threadpool(_collect, request.app, secs, rng, run_ids, since, until)
    md = build_markdown(data, note)
    import secrets as _s
    rid = time.strftime("r%Y%m%d-%H%M%S-") + _s.token_hex(2)
    meta = {"id": rid, "created": data["generated"], "sections": secs, "range": rng, "runs": run_ids, "chars": len(md),
            "open_findings": sum(1 for f in data.get("findings") or [] if f["state"] not in ("DESCARTADO", "RESUELTO"))}
    d = _reports_dir()
    for name, content in ((f"{rid}.md", md), (f"{rid}.json", json.dumps(meta, ensure_ascii=False))):
        (d / name).write_text(content, "utf-8")
        if os.name == "posix":
            os.chmod(d / name, 0o600)
    return JSONResponse(meta, 201)


def _report_file(rid: str) -> Path | None:
    import re as _re
    if not _re.fullmatch(r"r\d{8}-\d{6}-[0-9a-f]{4}", rid or ""):
        return None
    p = _reports_dir() / f"{rid}.md"
    return p if p.is_file() else None


@router.get("/reports/{rid}")
async def get_report(rid: str, request: Request):
    if not _authed(request):
        return _deny()
    if not await run_in_threadpool(_ensure, request):
        return _off()
    p = _report_file(rid)
    if not p:
        return JSONResponse({"error": "informe no encontrado"}, 404)
    meta = json.loads((p.with_suffix(".json")).read_text("utf-8")) if p.with_suffix(".json").exists() else {"id": rid}
    return JSONResponse({**meta, "markdown": p.read_text("utf-8")})


@router.delete("/reports/{rid}")
async def delete_report(rid: str, request: Request) -> JSONResponse:
    if not _authed(request):
        return _deny()
    if not await run_in_threadpool(_ensure, request):
        return _off()
    p = _report_file(rid)
    if not p:
        return JSONResponse({"error": "informe no encontrado"}, 404)
    p.unlink()
    p.with_suffix(".json").unlink(missing_ok=True)
    return JSONResponse({"ok": True})
