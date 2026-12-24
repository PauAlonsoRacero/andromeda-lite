"""
alerts.py — Sistema de alertas del sistema.

Monitoriza el estado del sistema y genera alertas cuando:
  - La VRAM supera el umbral (>85%)
  - Las respuestas del chat de la última hora tardan de media más que el umbral (30 s)
  - Falla más del 10% de las respuestas de la última hora
  - Ollama se desconecta
  - Un modelo o una evaluación empeora

Endpoints:
  GET  /api/alerts          → alertas activas
  GET  /api/alerts/history  → historial de alertas
  POST /api/alerts/check    → ejecutar check manual
  PUT  /api/alerts/config   → configurar thresholds
"""

import logging
import datetime
import time
from datetime import timezone
from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

logger = logging.getLogger("andromeda.alerts")
router = APIRouter()

# Config por defecto
DEFAULT_THRESHOLDS = {
    "vram_pct":          85.0,   # % VRAM — alertar si supera
    "error_rate_pct":    10.0,   # % errores — alertar si supera
    "latency_ms":        30000,  # ms — alertar si supera
    "latency_increase":  50.0,   # % de aumento — alertar si supera
}

WINDOW_S = 3600      # errores y latencia: solo lo reciente, para que la alerta se apague sola
MIN_TURNS = 5        # con menos turnos, un fallo suelto no es una tendencia


def _recent_turns(request: Request) -> tuple[list[bool], list[float]]:
    """(éxito de cada turno del chat y del agente, ms de cada respuesta correcta del chat) de la última hora.
    Los cancelados no cuentan. El agente no entra en la latencia: un turno suyo puede durar minutos sin que nada vaya mal."""
    from app.metrics.summary import turns_from
    from app.routes.metrics import _spans, _trace_rows
    since = time.time() - WINDOW_S
    traces = _trace_rows(request, since)
    turns = turns_from(traces, _spans().turn_rows(since))
    return ([t["ok"] for t in turns if t["ok"] is not None],
            [float(t["latency_ms"]) for t in traces if t["success"] and t["latency_ms"]])


@router.get("")
async def get_alerts(request: Request) -> JSONResponse:
    """Ejecuta checks y retorna alertas activas ahora mismo."""
    alerts = await _run_checks(request)
    return JSONResponse(content={
        "alerts":    alerts,
        "count":     len(alerts),
        "critical":  sum(1 for a in alerts if a["level"] == "critical"),
        "warnings":  sum(1 for a in alerts if a["level"] == "warning"),
        "checked_at":datetime.datetime.now(timezone.utc).isoformat(),
    })


@router.post("/check")
async def manual_check(request: Request) -> JSONResponse:
    """Fuerza un check manual del sistema."""
    alerts = await _run_checks(request)
    return JSONResponse(content={"alerts": alerts, "count": len(alerts)})


@router.get("/config")
async def get_alert_config(request: Request) -> JSONResponse:
    config = getattr(request.app.state, 'alert_config', DEFAULT_THRESHOLDS.copy())
    return JSONResponse(content=config)


@router.put("/config")
async def update_alert_config(request: Request) -> JSONResponse:
    body = await request.json()
    config = getattr(request.app.state, 'alert_config', DEFAULT_THRESHOLDS.copy())
    config.update({k: v for k, v in body.items() if k in DEFAULT_THRESHOLDS})
    request.app.state.alert_config = config
    return JSONResponse(content={"success": True, "config": config})


async def _run_checks(request: Request) -> list[dict]:
    """Ejecuta todos los checks y retorna las alertas activas."""
    import httpx
    alerts   = []
    settings = request.app.state.settings
    hardware = request.app.state.hardware
    config   = getattr(request.app.state, 'alert_config', DEFAULT_THRESHOLDS.copy())

    def alert(level: str, title: str, message: str, metric: dict = None):
        alerts.append({
            "id":        f"{title.lower().replace(' ','-')}",
            "level":     level,  # critical | warning | info
            "title":     title,
            "message":   message,
            "metric":    metric or {},
            "timestamp": datetime.datetime.now(timezone.utc).isoformat(),
        })

    # ── Check 1: Ollama disponible ────────────────────────────────────────────
    try:
        async with httpx.AsyncClient(trust_env=False) as client:
            r = await client.get(f"{settings.ollama_base_url}/api/tags", timeout=5.0)
            if r.status_code != 200:
                alert("critical", "Ollama no disponible",
                      f"Ollama respondió con HTTP {r.status_code}")
    except Exception as exc:
        alert("critical", "Ollama sin conexión",
              f"No se puede conectar a Ollama: {exc}")

    # ── Check 2: VRAM ─────────────────────────────────────────────────────────
    if hardware.total_vram_gb > 0:
        try:
            from app.hardware.detector import HardwareDetector
            free_gb = HardwareDetector().get_current_vram_free()
            used_pct = ((hardware.total_vram_gb - free_gb) / hardware.total_vram_gb) * 100
            if used_pct > config["vram_pct"]:
                alert("warning", "VRAM alta",
                      f"VRAM al {used_pct:.1f}% ({free_gb:.1f}GB libre de {hardware.total_vram_gb:.1f}GB)",
                      {"vram_pct": round(used_pct,1), "free_gb": round(free_gb,1)})
        except Exception:
            pass

    # ── Checks 3 y 4: errores y latencia de la última hora ────────────────────
    # Salen de lo guardado en disco, igual que Analíticas: no se ponen a cero al reiniciar. Con pocos turnos no se avisa.
    try:
        turns, chat_ms = await run_in_threadpool(_recent_turns, request)
        if len(turns) >= MIN_TURNS:
            error_pct = 100 * sum(1 for ok in turns if not ok) / len(turns)
            if error_pct > config["error_rate_pct"]:
                alert("warning", "Tasa de errores alta",
                      f"El {error_pct:.1f}% de las respuestas de la última hora ha fallado",
                      {"error_rate_pct": round(error_pct, 1)})
        if len(chat_ms) >= MIN_TURNS:
            avg_latency = sum(chat_ms) / len(chat_ms)
            if avg_latency > config["latency_ms"]:
                alert("warning", "Latencia alta",
                      f"Las respuestas del chat tardan {avg_latency / 1000:.0f} s de media en la última hora "
                      f"(umbral: {config['latency_ms'] / 1000:.0f} s)",
                      {"latency_ms": round(avg_latency)})
    except Exception as exc:                                           # noqa: BLE001 — un check roto no tumba los demás, pero se anota
        logger.warning("alertas de errores y latencia sin comprobar: %s", exc)

    # ── Check 5: Especialistas configurados ───────────────────────────────────
    registry = request.app.state.registry
    active   = registry.get_active()
    if len(active) == 0:
        alert("warning", "Sin IAs activas",
              "No hay especialistas configurados. Ve a Modelos para activar IAs.")

    # ── Check 6: MLOps — un modelo nuevo empeora (ENV-MLOPS-04) ───────────────
    try:
        reg = getattr(request.app.state, "model_registry", None)
        for r in (reg.regressions() if reg else []):
            alert("warning", f"Versión peor que producción: {r['model']} {r['version']}",
                  f"Puntuación {r['candidate_score']} frente a {r['production_score']} en producción (tolerancia {r['tolerance']}).",
                  {"delta": r["delta"]})
        qh = getattr(request.app.state, "quality_history", None)
        for a in (qh.drift_alerts() if qh else []):
            alert(a["level"], a["title"], f"{a['kind']}: {a['metric']}", {k: a[k] for k in ("value", "from", "to") if k in a})
        eh = getattr(request.app.state, "eval_history", None)
        for c in (eh.regressions() if eh else []):
            alert("warning", f"Evaluación peor: {c['model']}",
                  "; ".join(f"{x['benchmark']} {x['from']}→{x['to']}" for x in c["regressions"])
                  + (" (el digest del modelo cambió)" if c["digest_changed"] else ""))
    except Exception:                                                  # noqa: BLE001 — las alertas nunca rompen el check
        pass

    return alerts
