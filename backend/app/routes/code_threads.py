"""routes/code_threads.py — HILOS de Andromeda Code (como los hilos de Claude Code). Lógica en `code/threads.py`.

GET  /api/code/threads?folder=<id>[&resolved=1]   → {"threads": [...], "attention": n, "runner": {...}}
POST /api/code/threads                            body {folder_id, title, task, model, parent?, opts?, isolation?: none|worktree} → hilo nuevo en cola
GET  /api/code/threads/{tid}[?after=<seq>]        → {"thread", "messages", "job"} (job: estado y aprobaciones pendientes)
POST /api/code/threads/{tid}/message              body {text} → mensaje de la persona (reabre si estaba resuelto)
POST /api/code/threads/{tid}/decision             body {message_id, choice} → contesta una tarjeta de decisión
POST /api/code/threads/{tid}/rename               body {title}
POST /api/code/threads/{tid}/resolve              body {resolved: bool}
POST /api/code/threads/{tid}/reminder             body {days} (0 lo quita; máx. 30)
POST /api/code/threads/{tid}/stop                 → corta el turno en marcha (el hilo queda «parado»)
POST /api/code/threads/{tid}/seen                 → marca leídas las respuestas del agente

Todas son POST de interfaz (el middleware ya exige el token de sesión). Ninguna ruta aprueba acciones de herramientas: eso sigue
siendo `/api/agent/jobs/{id}/approve`, que la interfaz del hilo usa con el `job_id` que devuelve el GET.
"""
from __future__ import annotations

import time

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.control_plane import code_threads as T

router = APIRouter(tags=["Code"])


def _store():
    from app.platform_support import paths
    return T.store_for(paths.data_dir())


def _err(exc: T.ThreadError) -> JSONResponse:
    return JSONResponse(status_code=exc.status, content={"error": True, "error_key": f"thr.e_{exc.code}", "code": exc.code})


def _folder_ok(fid: str) -> bool:
    from app.code.folders import FolderError, FolderRegistry
    from app.platform_support import paths
    try:
        FolderRegistry(paths.data_dir()).resolve(str(fid))
        return True
    except FolderError:
        return False


async def _body(request: Request) -> dict:
    try:
        b = await request.json()
    except ValueError:
        return {}
    return b if isinstance(b, dict) else {}


@router.get("")
async def list_threads(request: Request, folder: str = "", resolved: int = 0) -> JSONResponse:
    run = T.runner_for(request.app)
    rows = _store().list(folder or None, include_resolved=bool(resolved))
    atn = sum(1 for t in rows if not t["resolved"] and (t["state"] in ("blocked", "review_ready", "failed") or t["reminder_due"]))
    return JSONResponse({"threads": rows, "attention": atn, "runner": run.status()})


@router.post("")
async def create_thread(request: Request) -> JSONResponse:
    b = await _body(request)
    if b.get("incognito"):
        return _err(T.ThreadError("incognito", 400))
    fid = str(b.get("folder_id") or "")
    if not fid or not _folder_ok(fid):
        return _err(T.ThreadError("no_folder", 400))
    if b.get("isolation") == "worktree":
        from app.control_plane.thread_worktree import available
        from app.routes.code import _root
        if not available(_root(fid)):
            return _err(T.ThreadError("no_repo", 400))
    st = _store()
    try:
        task = T.clean_text(b.get("task"))
        t = st.create(fid, b.get("title") or task[:60], parent=str(b.get("parent") or ""), model=str(b.get("model") or ""),
                      opts=b.get("opts") if isinstance(b.get("opts"), dict) else {}, isolation=str(b.get("isolation") or "none"))
        st.add_message(t["id"], "user", task)
        t = T.wake(st, t["id"])
    except T.ThreadError as exc:
        return _err(exc)
    T.runner_for(request.app).kick()
    return JSONResponse({"thread": t})


def _job_info(request: Request, job_id: str) -> dict | None:
    if not job_id:
        return None
    from app.routes.agent import _jobs
    job = _jobs(request).get(job_id)
    if job is None:
        return None
    return {"id": job.id, "status": job.status, "pending_approvals": len(job.pending)}


@router.get("/{tid}")
async def get_thread(request: Request, tid: str, after: int = 0) -> JSONResponse:
    st = _store()
    t = st.get(tid)
    if t is None:
        return _err(T.ThreadError("not_found", 404))
    return JSONResponse({"thread": t, "messages": st.messages(tid, after=max(0, int(after))), "job": _job_info(request, t.get("job_id") or "")})


async def _thread_or_err(tid: str):
    t = _store().get(tid)
    return t, (None if t else _err(T.ThreadError("not_found", 404)))


@router.post("/{tid}/message")
async def post_message(request: Request, tid: str) -> JSONResponse:
    t, e = await _thread_or_err(tid)
    if e:
        return e
    b = await _body(request)
    st = _store()
    try:
        st.add_message(tid, "user", T.clean_text(b.get("text")))
        st.withdraw_decision(tid)             # escribir en el hilo responde en palabras: la tarjeta abierta se retira
        t = T.wake(st, tid)
    except T.ThreadError as exc:
        return _err(exc)
    T.runner_for(request.app).kick()
    return JSONResponse({"thread": t})


@router.post("/{tid}/decision")
async def answer_decision(request: Request, tid: str) -> JSONResponse:
    t, e = await _thread_or_err(tid)
    if e:
        return e
    b = await _body(request)
    st = _store()
    try:
        m = st.answer_decision(tid, str(b.get("message_id") or ""), b.get("choice") if isinstance(b.get("choice"), int) else -1)
        opt = m["data"]["options"][m["data"]["chosen"]]
        st.add_message(tid, "system", f"La persona eligió en la tarjeta «{m['data']['question']}»: {opt['label']}.", kind="decision_answer",
                       data={"decision": m["id"], "chosen": m["data"]["chosen"]})
        t = T.wake(st, tid)
    except T.ThreadError as exc:
        return _err(exc)
    T.runner_for(request.app).kick()
    return JSONResponse({"thread": t, "decision": m})


@router.post("/{tid}/rename")
async def rename(request: Request, tid: str) -> JSONResponse:
    t, e = await _thread_or_err(tid)
    if e:
        return e
    try:
        return JSONResponse({"thread": _store().update(tid, title=T.clean_title((await _body(request)).get("title")))})
    except T.ThreadError as exc:
        return _err(exc)


@router.post("/{tid}/resolve")
async def resolve(request: Request, tid: str) -> JSONResponse:
    t, e = await _thread_or_err(tid)
    if e:
        return e
    on = bool((await _body(request)).get("resolved", True))
    if on and t.get("job_id"):
        return _err(T.ThreadError("busy", 409))
    return JSONResponse({"thread": _store().update(tid, resolved=on, reminder_at=None if on else t.get("reminder_at"))})


@router.post("/{tid}/reminder")
async def reminder(request: Request, tid: str) -> JSONResponse:
    t, e = await _thread_or_err(tid)
    if e:
        return e
    try:
        days = int((await _body(request)).get("days", 0))
    except (TypeError, ValueError):
        return _err(T.ThreadError("bad_days", 422))
    if not 0 <= days <= 30:
        return _err(T.ThreadError("bad_days", 422))
    return JSONResponse({"thread": _store().update(tid, reminder_at=(time.time() + days * 86400) if days else None)})


@router.post("/{tid}/stop")
async def stop(request: Request, tid: str) -> JSONResponse:
    t, e = await _thread_or_err(tid)
    if e:
        return e
    if t.get("job_id"):
        from app.routes.agent import _jobs
        _jobs(request).cancel(t["job_id"])
    t = _store().update(tid, pending=0, state="stopped" if not t.get("job_id") else t["state"])
    T.runner_for(request.app).kick()
    return JSONResponse({"thread": t})


@router.post("/{tid}/seen")
async def seen(request: Request, tid: str) -> JSONResponse:
    t, e = await _thread_or_err(tid)
    if e:
        return e
    st = _store()
    return JSONResponse({"thread": st.update(tid, seen_seq=st.last_seq(tid))})
