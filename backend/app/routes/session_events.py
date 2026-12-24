"""GET /api/session/{id}/events — registro de eventos de solo lectura (Fase 0.4)."""
from __future__ import annotations

import asyncio

from app.agent import effect_journal
from app.platform_support import paths as _paths
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse

router = APIRouter(prefix="/api/session", tags=["Session"])


def _log(request: Request):
    from app.eventlog import get_eventlog

    log = getattr(request.app.state, "event_log", None)
    return log if log is not None else get_eventlog(_paths.data_dir())


@router.get("/health/summary")
async def health_summary(request: Request, limit: int = Query(5000, ge=100, le=20000)) -> JSONResponse:
    """Fase 17.1: agregados locales del agente (éxito por herramienta, motivos de parada, rondas, compactaciones, llamadas mal formadas).
    Solo metadatos del registro de eventos; nada sale de la máquina y el incógnito no aparece (no se guarda)."""
    from app.eventlog.health import aggregate
    evs = _log(request).recent(limit)
    return JSONResponse({"events": len(evs), **aggregate(evs)})


@router.get("/{session_id}/events")
async def session_events(session_id: str, request: Request, upto: int | None = Query(None, ge=0), after: int = Query(0, ge=0),
                         limit: int = Query(1000, ge=1, le=5000), state: bool = False) -> JSONResponse:
    """Eventos ordenados por `seq`. `upto=n` = estado de la sesión en `seq=n`; `state=true` añade el estado derivado (replay)."""
    if len(session_id) > 128:
        raise HTTPException(422, "id de sesión demasiado largo")
    log = _log(request)
    evs = log.events(session_id, upto, after=after, limit=limit)
    out = {"session_id": session_id, "events": evs, "count": len(evs)}
    if state:
        from app.eventlog.store import replay
        out["state"] = replay(log.events(session_id, upto, limit=5000))
    return JSONResponse(out)


def _runs(session_id: str, request: Request) -> list[dict]:
    """Interrumpidas = sin estado final Y que no estén corriendo ahora mismo en ESTE proceso (una recarga de la página no es un cierre)."""
    from app.agent.resume import interrupted_runs
    jm = getattr(request.app.state, "agent_jobs", None)
    vivos = {j.id for j in getattr(jm, "_jobs", {}).values() if j.status in ("running", "waiting_approval")} if jm else set()
    runs = [r for r in interrupted_runs(_log(request).events(session_id, limit=5000)) if r["run_id"] not in vivos]
    try:
        return effect_journal.review(_paths.data_dir(), runs)          # lo que consta en el diario y lo que se ve en el disco
    except Exception:                                                  # noqa: BLE001 — sin diario vale lo que dice el registro, que es más prudente
        return runs


@router.get("/{session_id}/interrupted")
async def interrupted(session_id: str, request: Request) -> JSONResponse:
    """Ejecuciones del agente que quedaron sin estado final (cierre inesperado). Alimenta la tarjeta Reanudar / Descartar."""
    if len(session_id) > 128:
        raise HTTPException(422, "id de sesión demasiado largo")
    from app.agent.resume import unresolved_effects
    return JSONResponse({"session_id": session_id, "runs": await asyncio.to_thread(_runs, session_id, request),
                         "unresolved": unresolved_effects(_log(request).events(session_id, limit=5000))})   # POST-HAR-02: efecto desconocido


@router.post("/{session_id}/runs/{run_id}/discard")
async def discard_run(session_id: str, run_id: str, request: Request) -> JSONResponse:
    if not any(r["run_id"] == run_id for r in await asyncio.to_thread(_runs, session_id, request)):
        raise HTTPException(404, "esa ejecución no está interrumpida")
    log = _log(request)
    log.append(session_id, "state_change", {"state": "discarded"}, run_id=run_id)
    return JSONResponse({"ok": True})


@router.post("/{session_id}/runs/{run_id}/resume")
async def resume_run(session_id: str, run_id: str, request: Request) -> JSONResponse:
    """Devuelve el mensaje con el que continuar y marca la ejecución como reanudada. NO ejecuta nada: nunca repite una herramienta `unsafe`."""
    from app.agent.resume import resume_message
    run = next((r for r in await asyncio.to_thread(_runs, session_id, request) if r["run_id"] == run_id), None)
    if run is None:
        raise HTTPException(404, "esa ejecución no está interrumpida")
    _log(request).append(session_id, "state_change", {"state": "resumed"}, run_id=run_id)
    from app.data import turn_log
    message = resume_message(run)
    await asyncio.to_thread(effect_journal.offer, _paths.data_dir(), session_id, run_id, message)
    await asyncio.to_thread(turn_log.offer, _paths.data_dir(), session_id, run_id, message)      # con este mensaje se recupera el trabajo guardado
    return JSONResponse({"message": message, "blocked": [c["name"] for c in run["blocked"]]})


@router.post("/{session_id}/rewind")
async def session_rewind(session_id: str, request: Request) -> JSONResponse:
    """Registra `rewind{to_seq}`: los eventos posteriores quedan «superseded» para la vista (nunca se borra ni se reescribe nada).
    No toca archivos: restaurarlos es la acción aparte de `/api/files/checkpoints/{id}/restore`."""
    if len(session_id) > 128:
        raise HTTPException(422, "id de sesión demasiado largo")
    body = await request.json() if request.headers.get("content-length", "0") != "0" else {}
    log = _log(request)
    to = body.get("to_seq")
    top = max([e["seq"] for e in log.events(session_id, limit=5000)] or [0])
    if not isinstance(to, int) or isinstance(to, bool) or to < 0 or to > top:
        raise HTTPException(422, f"to_seq debe ser un entero entre 0 y {top}")
    seq = log.append(session_id, "rewind", {"to_seq": to})
    return JSONResponse({"seq": seq, "to_seq": to})
