"""
routes/chat_jobs.py — Respuestas progresivas para la app de escritorio.

El escritorio no puede leer una respuesta a trozos: en macOS, WKWebView no
entrega el cuerpo de una petición fetch de forma incremental. Por eso pedía la
respuesta entera y la pintaba de golpe tras 15-30 segundos de espera muda.

Aquí la respuesta se genera en streaming en el propio backend (el mismo camino
que usa el navegador, con todas sus capacidades) y se va acumulando en un
"trabajo" en memoria. La interfaz consulta ese trabajo cada ~100 ms y recibe
solo el texto nuevo y la fase actual (buscando, pensando, escribiendo). El
resultado es el mismo efecto de escritura progresiva, y funciona en cualquier
webview porque solo usa peticiones normales.

Efecto secundario deseable: el escritorio deja de ir por un camino distinto del
navegador. Mantener dos caminos es lo que provocó que la búsqueda web y la
creación de archivos no existieran en escritorio durante semanas.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse

from app.core.runs.events import RunEmitter
from app.core.runs.transport import EventBuffer, TTL_FINAL_S, to_sse

logger = logging.getLogger("andromeda.chat_jobs")
router = APIRouter(prefix="/api/chat/jobs", tags=["Chat"])

_jobs: dict[str, dict] = {}
_TTL_S = 600            # un trabajo olvidado se descarta a los 10 minutos
# N41-015: límites en bytes/caracteres (MAX_EVENTS solo cuenta elementos). Superarlos NO pierde en silencio: la
# respuesta termina como incompleta/truncada conservando el texto parcial y se deja de leer del upstream (backpressure).
MAX_JOB_TEXT = 4_000_000        # caracteres de texto acumulado por trabajo
MAX_LINE_CHARS = 1_048_576      # una línea SSE del upstream
DELTA_EVENT_CHARS = 8_000       # un delta grande se reparte en eventos < MAX_TEXT de events.redact (sin pérdida)


def _owner(request: Request) -> str:
    """N41-013: identidad dueña del trabajo. Sesión de cuenta válida → `u:<id>`; sin cuenta (modo local de un solo
    usuario) → `anon`. Un job ajeno responde como inexistente (no revela que el UUID existe)."""
    from app.routes import auth as _auth
    try:
        user = _auth.current_user(request)
    except Exception:                                      # noqa: BLE001 — fallo de verificación = sin identidad
        user = None
    return f"u:{user['id']}" if user else "anon"


def _own(job_id: str, request: Request) -> dict | None:
    job = _jobs.get(job_id)
    if job is None or job.get("owner", "anon") != _owner(request):
        return None
    return job


def _fail(job: dict, error: dict, tipo: str = "run.failed", **payload) -> None:
    """Primer terminal gana: error/cancelación no se sobrescriben (estado monótono)."""
    if job.get("error") is None:
        job["error"] = error
        _emit(job, tipo, **payload)


def _emit(job: dict, tipo: str, **payload) -> None:
    """P57/P58: el mismo trabajo publica eventos versionados (cursor propio, independiente del offset de texto)."""
    em = job.get("emitter")
    if em is None or em.terminal:
        return
    if tipo in ("run.completed", "run.failed"):                # P41: goal_completion_rate
        from app.observability import agent_metrics as _am
        _am.inc("runs_completed" if tipo == "run.completed" else "runs_failed")
    try:
        job["buffer"].push(em.emit(tipo, **payload))
    except ValueError:
        logger.debug("evento de ejecución rechazado: %s", tipo)


def _purge() -> None:
    limite = time.time() - _TTL_S
    for jid in [j for j, d in _jobs.items() if d["ts"] < limite or (d.get("buffer") and d["buffer"].expired())]:
        tarea = _jobs[jid].get("task")
        if tarea and not tarea.done():
            tarea.cancel()
        _jobs.pop(jid, None)


def _transport_for(request: Request):
    """Cliente hacia el propio backend.

    En producción se usa la conexión real de loopback, que sí transmite a
    trozos. En los tests no hay servidor escuchando (TestClient), así que se
    llama a la aplicación directamente.
    """
    if request.url.hostname == "testserver":
        return httpx.ASGITransport(app=request.app), "http://testserver"
    return None, str(request.base_url).rstrip("/")


async def _run(job: dict, request: Request, body: dict, headers: dict) -> None:
    transport, base = _transport_for(request)
    final_visto = False
    try:
        # timeout=None a propósito: una respuesta del modelo local puede tardar minutos.
        async with httpx.AsyncClient(transport=transport, timeout=None,  # nosec B113
                                     trust_env=False) as client:
            async with client.stream("POST", f"{base}/api/chat",
                                     json=body, headers=headers) as resp:
                if resp.status_code != 200:
                    texto = (await resp.aread()).decode("utf-8", "replace")
                    try:
                        err = json.loads(texto)
                    except ValueError:
                        err = {"message": f"HTTP {resp.status_code}"}
                    _fail(job, err, code="internal", message=str(err)[:300])
                    return
                async for linea in resp.aiter_lines():
                    if len(linea) > MAX_LINE_CHARS:                      # N41-015: evento enorme, no se acumula
                        _fail(job, {"message": "event too large", "incomplete": True, "truncated": True},
                              code="internal", message="event too large")
                        break
                    if not linea.startswith("data: "):
                        continue
                    dato = linea[6:].strip()
                    if dato == "[DONE]":
                        break
                    try:
                        chunk = json.loads(dato)
                    except ValueError:
                        continue
                    if not isinstance(chunk, dict):
                        continue
                    meta = chunk.get("metadata") or {}
                    if chunk.get("is_final"):
                        final_visto = True
                        if meta.get("error"):
                            _fail(job, {"message": chunk.get("content") or "error",
                                        **{k: meta[k] for k in ("error_kind", "too_long") if meta.get(k)}},
                                  code="internal", message=str(chunk.get("content") or "error")[:300])
                        job["meta"] = meta
                        if meta.get("token_cascade"):
                            _emit(job, "usage.updated", num_ctx=meta["token_cascade"].get("num_ctx"),
                                  saturation=meta["token_cascade"].get("saturacion"))
                    elif isinstance(meta.get("thinking_delta"), str):
                        job["thinking"] = (job.get("thinking", "") + meta["thinking_delta"])[:30_000]
                    elif meta.get("stage") == "progress":
                        job["progress"] = {"done": meta.get("done"), "total": meta.get("total")}
                    elif meta.get("phase"):
                        job["phase"] = meta["phase"]
                        job["detail"] = meta.get("detail")                    # UI7-STEPS: p. ej. nº de fuentes leídas
                        _emit(job, "phase.changed", phase=str(meta["phase"]))
                    elif meta.get("placeholder"):
                        job["phrase"] = meta["placeholder"]
                        job["phase"] = "thinking"
                    elif chunk.get("content"):
                        contenido = str(chunk["content"])
                        if len(job["text"]) + len(contenido) > MAX_JOB_TEXT:   # N41-015: tope; se conserva el parcial
                            job["truncated"] = True
                            _fail(job, {"message": "response too large", "incomplete": True, "truncated": True},
                                  code="internal", message="response too large")
                            break
                        job["text"] += contenido
                        if job["phase"] != "writing":
                            _emit(job, "phase.changed", phase="writing")
                        job["phase"] = "writing"
                        job["specialist"] = chunk.get("specialist_id")
                        for i in range(0, len(contenido), DELTA_EVENT_CHARS):
                            _emit(job, "message.delta", text=contenido[i:i + DELTA_EVENT_CHARS])
                    job["ts"] = time.time()
                # N41-011: sin final (EOF/[DONE] prematuro, p. ej. HTTP 200 + texto + EOF) NO es completed.
                if not final_visto:
                    job["incomplete"] = True
                    _fail(job, {"message": "stream ended before final", "incomplete": True},
                          code="interrupted", message="stream ended before final")
    except asyncio.CancelledError:
        job["cancelled"] = True
        _fail(job, {"message": "cancelled"}, "run.cancelled", by="user")
        raise
    except Exception as exc:                              # noqa: BLE001
        logger.warning(f"Trabajo de chat falló: {exc}")
        _fail(job, {"message": str(exc)}, code="internal", message=str(exc)[:300])
    finally:
        job["done"] = True
        if final_visto:                                   # solo un final real completa (error/cancel ya son terminales)
            _emit(job, "run.completed", final_text_len=len(job["text"]))


@router.post("")
async def start(request: Request) -> JSONResponse:
    """Arranca una respuesta y devuelve el id para consultar su progreso."""
    _purge()
    try:
        body = await request.json()
    except ValueError:
        return JSONResponse({"error_key": "err.invalid_input"}, status_code=400)
    if not isinstance(body, dict):
        return JSONResponse({"error_key": "err.invalid_input"}, status_code=400)
    body["stream"] = True
    headers = {"Content-Type": "application/json"}
    # Marca de llamada interna: el limitador no la cuenta dos veces.
    interno = getattr(request.app.state, "internal_token", None)
    if interno:
        headers["X-Andromeda-Internal"] = interno
    token = request.headers.get("X-Andromeda-Token")
    if token:
        headers["X-Andromeda-Token"] = token
    if request.headers.get("Authorization"):
        headers["Authorization"] = request.headers["Authorization"]

    job_id = str(uuid.uuid4())
    if interno:
        headers["X-Andromeda-Run-ID"] = job_id
    job = {"text": "", "phase": "thinking", "phrase": None, "specialist": None,
           "meta": None, "error": None, "done": False, "ts": time.time(),
           "owner": _owner(request), "project_id": body.get("project_id")}
    incog = bool(body.get("incognito"))
    store = getattr(request.app.state, "run_store", None)               # P59: persistencia (nunca en incógnito)
    sinks = []
    if store is not None and store.start(job_id, project_id=body.get("project_id"), kind="chat", incognito=incog):
        sinks.append(lambda ev, _s=store, _i=incog: _s.record(ev, incognito=_i))
        try:                                                            # P70: autoridad efectiva al empezar
            from app.control_plane import run_inspector as inspector
            store.add_inspection(job_id, inspector.current(run_id=job_id, model=str(body.get("model") or "")[:80] or None,
                                                           incognito=incog), incognito=incog)
        except Exception:                                               # noqa: BLE001 — inspeccionar nunca rompe el chat
            pass
    job["emitter"] = RunEmitter(job_id, body.get("project_id"), sinks=sinks)
    job["buffer"] = EventBuffer(job_id)
    _emit(job, "run.started", kind="chat", model=str(body.get("model") or "")[:80])
    _jobs[job_id] = job
    job["task"] = asyncio.create_task(_run(job, request, body, headers))
    return JSONResponse({"job_id": job_id})


@router.get("/{job_id}")
async def poll(job_id: str, request: Request, since: int = 0, cursor: int | None = None, thinking_since: int = 0) -> JSONResponse:
    """Texto nuevo desde `since`, fase actual y, al terminar, los metadatos.
    Con `cursor` (P58) devuelve además los eventos posteriores (o snapshot si hubo hueco) y NO descarta el trabajo hasta
    `POST /{id}/ack` o hasta que expire (TTL_FINAL_S)."""
    job = _own(job_id, request)
    if job is None:
        return JSONResponse(status_code=404, content={"error_key": "err.not_found"})
    eventos = job["buffer"].since(max(0, cursor)) if cursor is not None and job.get("buffer") else None
    since = max(0, min(since, len(job["text"])))
    thinking = job.get("thinking", "")
    respuesta = {
        "thinking_delta": thinking[max(0, thinking_since):],
        "thinking_offset": len(thinking),
        "progress": job.get("progress"),
        "delta": job["text"][since:],
        "offset": len(job["text"]),
        "phase": job["phase"],
        "phrase": job["phrase"],
        "detail": job.get("detail"),
        "specialist": job["specialist"],
        "done": job["done"],
        "incomplete": bool(job.get("incomplete")),
    }
    if job["done"]:
        respuesta["meta"] = job["meta"] or {}
        respuesta["error"] = job["error"]
        # Una vez entregado el final, el trabajo ya no hace falta (en modo cursor, hasta el ack o el TTL).
        if since >= len(job["text"]) and eventos is None:
            _jobs.pop(job_id, None)
    if eventos is not None:
        respuesta.update(eventos, ttl_final_s=TTL_FINAL_S)
    return JSONResponse(respuesta)


@router.post("/{job_id}/ack")
async def ack(job_id: str, request: Request, cursor: int | None = None, offset: int | None = None) -> JSONResponse:
    """El cliente confirma que recibió el final/error: el trabajo puede descartarse.
    N41-014: un trabajo ACTIVO no se descarta (409); con `offset`/`cursor` el ack solo vale si el cliente ya consumió
    todo el texto/los eventos hasta el terminal (si no, 409 y el trabajo sigue consultable)."""
    job = _own(job_id, request)
    if job is None:
        return JSONResponse({"acked": False})
    if not job["done"]:
        return JSONResponse(status_code=409, content={"acked": False, "reason": "active"})
    buf = job.get("buffer")
    if (offset is not None and offset < len(job["text"])) or \
            (cursor is not None and buf is not None and cursor < buf.state()["last_seq"]):
        return JSONResponse(status_code=409, content={"acked": False, "reason": "undelivered"})
    _jobs.pop(job_id, None)
    if buf is not None:
        buf.ack()
    return JSONResponse({"acked": True})


@router.get("/{job_id}/events")
async def events_sse(job_id: str, request: Request, cursor: int = 0):
    """Los mismos eventos por SSE (navegador). `Last-Event-ID`/`cursor` para reanudar; termina al cerrar la ejecución."""
    job = _own(job_id, request)
    if job is None or not job.get("buffer"):
        return JSONResponse(status_code=404, content={"error_key": "err.not_found"})

    async def gen():
        cur = cursor
        while True:
            r = job["buffer"].since(cur)
            if r["snapshot"] is not None:
                yield ("event: snapshot\ndata: " + json.dumps(r["snapshot"], ensure_ascii=False) + "\n\n").encode("utf-8")
            for e in r["events"]:
                yield to_sse(e)
            cur = r["cursor"]
            if job["done"] and not r["events"]:
                return
            await asyncio.sleep(0.1)
    return StreamingResponse(gen(), media_type="text/event-stream")


@router.delete("/{job_id}")
async def cancel(job_id: str, request: Request) -> JSONResponse:
    """Detiene la generación (botón de parar). N41-014: solicitar ≠ confirmar. Si la tarea sigue viva el trabajo se
    conserva (consultable por su dueño) hasta que termine y expire; `confirmed` indica si ya terminó."""
    job = _own(job_id, request)
    if job is None:
        return JSONResponse({"cancelled": False})            # inexistente o ajeno: indistinguible
    store = getattr(request.app.state, "run_store", None)
    if store is not None:
        store.request_cancel(job_id)
    job["cancel_requested"] = True
    tarea = job.get("task")
    viva = bool(tarea and not tarea.done())
    if viva:
        tarea.cancel()
    else:
        _jobs.pop(job_id, None)
    return JSONResponse({"cancelled": True, "confirmed": not viva})
