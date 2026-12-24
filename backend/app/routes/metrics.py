"""
metrics.py — /api/metrics: contrato único de datos para los gráficos de MLOps (1.3).

  GET /api/metrics/catalog
  GET /api/metrics/query?metric=latency_p95&range=24h[&bucket=300][&group=model]
  GET /api/metrics/summary?range=7d
  POST /api/metrics/report {range, format, lang, save}
"""
from __future__ import annotations

import json
import sqlite3
import time

from fastapi import APIRouter, Body, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response

from app.core.db import open_db
from app.metrics.agent_spans import AgentSpanStore
from app.metrics.gpu import GpuStore, take_and_store
from app.metrics.evalmatrix import EvalError, EvalStore
from app.metrics.quality import report as quality_report
from app.metrics.query import METRICS, RANGES, catalog, group_rows, parse_ts, query_metric, tool_summary
from app.metrics import summary as summ

router = APIRouter(prefix="/api/metrics", tags=["Metrics"])
MAX_ROWS = 50_000


def _usage_rows(since: float) -> list[dict]:
    from app.routes.agent import _data_dir
    path = _data_dir() / "context_metrics.db"
    if not path.exists():
        return []
    c = open_db(path)
    c.row_factory = sqlite3.Row
    try:
        cur = c.execute("SELECT ts,model,num_ctx,prompt_eval_count,eval_count,total_ms,load_ms,eval_ms,truncated "
                        "FROM usage WHERE ts>=? ORDER BY ts DESC LIMIT ?", (since, MAX_ROWS))
        return [dict(r) for r in cur]
    except sqlite3.Error:
        return []
    finally:
        c.close()


def _trace_rows(request: Request, since: float) -> list[dict]:
    store = getattr(request.app.state, "store", None)
    path = getattr(store, "db_path", None)
    if not path:
        return []
    c = open_db(path)
    c.row_factory = sqlite3.Row
    try:
        cur = c.execute("SELECT timestamp,ttft_ms,latency_ms,success,degraded,strategy_effective FROM traces "
                        "ORDER BY timestamp DESC LIMIT ?", (MAX_ROWS,))
        out = []
        for r in cur:
            ts = parse_ts(r["timestamp"])
            if ts is None or ts < since:
                continue
            out.append({"ts": ts, "ttft_ms": r["ttft_ms"], "latency_ms": r["latency_ms"],
                        "success": bool(r["success"]), "degraded": bool(r["degraded"]),
                        "model": r["strategy_effective"]})
        return out
    except sqlite3.Error:
        return []
    finally:
        c.close()


def _spans() -> AgentSpanStore:
    from app.routes.agent import _data_dir
    return AgentSpanStore(_data_dir() / "agent_spans.db")


def _gpu() -> GpuStore:
    from app.routes.agent import _data_dir
    return GpuStore(_data_dir() / "gpu_samples.db")


@router.get("/catalog")
async def get_catalog() -> JSONResponse:
    return JSONResponse({"metrics": catalog(), "ranges": list(RANGES)})


@router.get("/query")
async def query(request: Request, metric: str = Query(...), range: str = Query("24h"),
                bucket: int | None = Query(None, ge=10, le=7 * 86400),
                group: str | None = Query(None, pattern="^(model|tool)$")) -> JSONResponse:
    if metric not in METRICS:
        raise HTTPException(404, f"métrica desconocida: {metric}")
    if range not in RANGES:
        raise HTTPException(422, f"rango no válido: {range} (usa {', '.join(RANGES)})")
    range_s = RANGES[range]
    now = time.time()
    since = now - range_s
    source = METRICS[metric]["source"]
    if group and (group == "tool") != (source == "tools"):
        raise HTTPException(422, "group=tool solo vale para métricas de herramientas (y group=model para el resto)")
    rows = (_usage_rows(since) if source == "usage" else _spans().tool_rows(since) if source == "tools"
            else _gpu().rows(since) if source == "gpu" else _trace_rows(request, since))
    if not group:
        return JSONResponse(query_metric(metric, rows, range_s, bucket, now))
    groups = {k: query_metric(metric, v, range_s, bucket, now) for k, v in group_rows(rows, group).items()}
    first = next(iter(groups.values()), None)
    return JSONResponse({"groups": {k: v["series"] for k, v in groups.items()},
                         "unit": METRICS[metric]["unit"],
                         "meta": {"metric": metric, "group": group, "range_s": range_s,
                                  "bucket_s": first["meta"]["bucket_s"] if first else None,
                                  "n": sum(v["meta"]["n"] for v in groups.values())}})


async def _summary(request: Request, range_: str) -> dict:
    if range_ not in summ.DAYS and range_ not in summ.HOURS:
        raise HTTPException(422, f"rango no válido: {range_} (usa {', '.join(RANGES)})")
    from fastapi.concurrency import run_in_threadpool

    from app.metrics.agent_spans import MAX_RUNS
    from app.observability.store import trace_policy
    now = time.time()
    since = summ.previous_since(range_, now)                             # también el periodo anterior, para comparar
    mcp = [{"ts": parse_ts(e["timestamp"]), "tool": e["tool"], "ms": e["latency_ms"], "ok": e["success"], "denied": False}
           for e in request.app.state.metrics.tool_calls()]              # las del chat por MCP solo están en memoria

    def leer() -> dict:
        traces, runs = _trace_rows(request, since), _spans().turn_rows(since)
        return summ.build(range_, now, traces=traces, runs=runs, usage=_usage_rows(since), tools=_spans().tool_rows(since) + mcp,
                          capped=len(traces) >= trace_policy()["limit"] or len(runs) >= MAX_RUNS)

    return await run_in_threadpool(leer)


@router.get("/summary")
async def summary(request: Request, range: str = Query("7d")) -> JSONResponse:
    """Portada de Analíticas: turnos, éxito, tiempos, tokens, actividad por hora o día, modelos y herramientas del periodo.
    Todo sale de lo guardado en disco (chat + agente): no se pone a cero al reiniciar."""
    return JSONResponse(await _summary(request, range))


@router.post("/report", response_model=None)
async def report_file(request: Request, body: dict = Body(...)) -> Response:
    """Informe de Analíticas en PDF, Word o Excel: {range, format, lang, save}. Solo cifras: ni títulos ni texto de conversaciones.
    Con `save` se escribe en Descargas (la app de escritorio no tiene descargas de navegador)."""
    from fastapi.concurrency import run_in_threadpool

    from app.metrics import report
    fmt, lang = str(body.get("format") or "pdf"), str(body.get("lang") or "es")
    if fmt not in report.FORMATS:
        raise HTTPException(422, f"formato no válido: {fmt} (usa {', '.join(report.FORMATS)})")
    data = await _summary(request, str(body.get("range") or "7d"))
    fb = getattr(request.app.state, "feedback_store", None)
    votes = quality_report(fb.votes(), since=data["since"])["overall"] if fb is not None else None
    name = report.file_name(data, fmt, lang)
    blob = await run_in_threadpool(report.render, data, fmt, lang, votes)
    if body.get("save"):
        from app.execution.downloads import write_bytes
        from app.routes.save_file import _downloads_dir
        try:
            target = await run_in_threadpool(write_bytes, _downloads_dir(), name, blob)
        except OSError as exc:
            raise HTTPException(500, f"no se pudo guardar: {exc.strerror or exc}") from exc
        return JSONResponse({"saved": True, "name": target.name})
    return Response(blob, media_type=report.FORMATS[fmt], headers={
        "Content-Disposition": f'attachment; filename="{name}"', "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})


@router.get("/agent/runs")
async def agent_runs(limit: int = Query(30, ge=1, le=200)) -> JSONResponse:
    """Últimos turnos del agente con su nº de pasos y de errores (para elegir cuál ver en la cascada)."""
    return JSONResponse({"runs": _spans().runs(limit)})


@router.get("/agent/runs/{run_id}")
async def agent_run(run_id: int) -> JSONResponse:
    """Cascada de un turno: pasos con inicio y duración (ms desde el comienzo del turno)."""
    r = _spans().run(run_id)
    if r is None:
        raise HTTPException(404, "turno no encontrado")
    return JSONResponse(r)


@router.get("/agent/real-use")
async def agent_real_use(request: Request, range: str = Query("7d"), model: str | None = Query(None)) -> JSONResponse:
    """Caja negra del uso real por modelo (solo metadatos: tiempos, nombres de herramienta, recuentos) + señales a mirar."""
    if range not in RANGES:
        raise HTTPException(422, f"rango no válido: {range} (usa {', '.join(RANGES)})")
    from app.metrics import uso_real as _ur
    from app.routes.agent import _data_dir
    res = _ur.resumen(_data_dir() / "agent_spans.db", time.time() - RANGES[range], model)
    nat: set[str] = set()
    try:
        from app.providers import model_class as _mc
        _p = json.loads((_data_dir() / "model_profiles.json").read_text("utf-8"))
        nat = {m for m in _p if (_r := _mc.auditoria_de(m, _p)) and _r.get("nativo") and not _r.get("expired")}
    except (OSError, ValueError):
        pass
    return JSONResponse({**res, "range_s": RANGES[range], "nativos": sorted(nat), "hallazgos": _ur.hallazgos(res, nat)})


@router.get("/agent/tools")
async def agent_tools(range: str = Query("24h")) -> JSONResponse:
    if range not in RANGES:
        raise HTTPException(422, f"rango no válido: {range} (usa {', '.join(RANGES)})")
    rows = _spans().tool_rows(time.time() - RANGES[range])
    return JSONResponse({"tools": tool_summary(rows), "range_s": RANGES[range], "n": len(rows)})


@router.get("/hardware/live")
async def hardware_live(request: Request) -> JSONResponse:
    """Toma una muestra AHORA de la GPU NVIDIA (máx. una cada 2 s), la guarda y la devuelve con lo que costó medirla.
    Sin GPU NVIDIA: {available:false}. No hay sondeo en segundo plano: solo se muestrea mientras la pantalla lo pide."""
    from fastapi.concurrency import run_in_threadpool
    run = getattr(request.app.state, "gpu_run", None)          # inyectable en pruebas
    r = await run_in_threadpool(take_and_store, _gpu(), run)
    last = None
    if r["sample"]:
        last = r["sample"]
    else:
        rows = _gpu().rows(time.time() - 60)
        if rows:
            last = {"ts": rows[0]["ts"], "sample_ms": rows[0]["sample_ms"], "gpus": [rows[0]]}
    return JSONResponse({"available": r["available"] or last is not None, "throttled": r["throttled"], "sample": last})


@router.get("/recap")
async def recap(request: Request, range: str = Query("30d"), tz_offset_min: int = Query(0)) -> JSONResponse:
    """«Tu resumen»: recuentos de tu actividad (local, sin modelo). `tz_offset_min` = Date.getTimezoneOffset() del navegador."""
    from fastapi.concurrency import run_in_threadpool

    from app.insights.recap import recap as build
    cs = getattr(request.app.state, "chat_store", None)
    if cs is None:
        return JSONResponse(status_code=503, content={"error": "almacén de conversaciones no disponible", "error_key": "err.not_found"})
    try:
        return JSONResponse(await run_in_threadpool(build, cs, range, tz_offset_min))
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})


@router.get("/system/live")
async def system_live(request: Request) -> JSONResponse:
    """Memoria y disco AHORA (RAM, swap, disco de los datos, tamaño de datos y modelos, modelos cargados en Ollama)."""
    import httpx
    from fastapi.concurrency import run_in_threadpool

    from app.metrics import system as sysm
    from app.routes.agent import _data_dir
    perfil = getattr(request.app.state, "memory_profile", None)
    try:
        facts = len(perfil.get()["facts"]) if perfil is not None else None
    except Exception:                                           # noqa: BLE001
        facts = None
    out = await run_in_threadpool(sysm.sample, _data_dir(), models_dir=getattr(request.app.state, "ollama_models_dir", None), facts=facts)
    loaded = None
    try:
        base = request.app.state.settings.ollama_base_url.rstrip("/")
        async with httpx.AsyncClient(timeout=2, trust_env=False) as c:
            r = await c.get(f"{base}/api/ps")
            if r.status_code == 200:
                loaded = [{"model": m.get("name"), "size": m.get("size"), "size_vram": m.get("size_vram")} for m in r.json().get("models", [])]
    except Exception:                                           # noqa: BLE001
        pass
    out["loaded"] = loaded
    return JSONResponse(out)


@router.get("/quality")
async def quality(request: Request, range: str = Query("30d")) -> JSONResponse:
    """Calidad percibida (👍/👎) con intervalo de Wilson al 95 %; bajo `min_labels` votos la interfaz no debe dar una nota."""
    if range not in RANGES:
        raise HTTPException(422, f"rango no válido: {range} (usa {', '.join(RANGES)})")
    fb = getattr(request.app.state, "feedback_store", None)
    votes = fb.votes() if fb is not None else []
    out = quality_report(votes, since=time.time() - RANGES[range])
    out["limit_note"] = len(votes) >= 200       # FeedbackStore solo conserva los últimos 200 votos
    return JSONResponse(out)


def _eval() -> EvalStore:
    from app.routes.agent import _data_dir
    return EvalStore(_data_dir() / "eval_matrix.db")


@router.get("/eval")
async def eval_matrix(last: int = Query(6, ge=1, le=12)) -> JSONResponse:
    """Matriz casos × ejecuciones de evaluación y las regresiones (pasaba antes, falla ahora)."""
    return JSONResponse(_eval().matrix(last))


@router.post("/eval/import")
async def eval_import(body: dict = Body(...)) -> JSONResponse:
    """Importa el informe JSON de `eval/quality_eval.py --json`. Solo se guardan ids, categorías y notas."""
    try:
        rid = _eval().add(body.get("report"), label=str(body.get("label") or ""))
    except EvalError as exc:
        raise HTTPException(422, str(exc)) from exc
    return JSONResponse({"id": rid})


@router.delete("/eval/{run_id}")
async def eval_delete(run_id: int) -> JSONResponse:
    if not _eval().delete(run_id):
        raise HTTPException(404, "ejecución no encontrada")
    return JSONResponse({"ok": True})
