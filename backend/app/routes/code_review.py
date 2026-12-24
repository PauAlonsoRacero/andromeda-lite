"""routes/code_review.py — «Revisión» de cada conversación de Andromeda Code y lo que es propio de un hilo.

GET  /api/code/folders/{fid}/review?conv=<id>        → turnos con archivos, hallazgos y comprobaciones de ESA conversación
POST /api/code/folders/{fid}/review/findings/{id}    body {conv, state: open|fixed|dismissed}
GET  /api/code/threads/{tid}/review                  → lo mismo para un hilo, más `folder` (dónde están sus cambios) y `worktree`
POST /api/code/threads/{tid}/worktree                body {action: apply|discard, confirm: true}
GET/PUT /api/code/threads/{tid}/files                body {paths: [...]} → archivos fijados del hilo
DELETE /api/code/threads/{tid}                       body {confirm: true} si su carpeta aislada tiene cambios sin llevar a la tuya
PUT  /api/code/thread-settings                       body {parallel: 1-4} → hilos a la vez
"""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from app.control_plane import code_review as R
from app.control_plane import code_threads as T
from app.control_plane import thread_worktree as W
from app.data.thread_data import FINDING_STATES, conv_of
from app.routes.code import _root, _store as _versions
from app.routes.code_threads import _body, _err, _store, _thread_or_err

router = APIRouter(prefix="/api/code", tags=["Code"])


def _data():
    from app.data.thread_data import data_for
    from app.platform_support import paths
    return data_for(paths.data_dir())


@router.get("/folders/{fid}/review")
async def folder_review(fid: str, conv: str) -> JSONResponse:
    return JSONResponse(await asyncio.to_thread(lambda: R.overview(_versions(fid), _data(), conv[:200])))


@router.post("/folders/{fid}/review/findings/{hid}")
async def set_finding(fid: str, hid: str, request: Request) -> JSONResponse:
    _root(fid)
    b = await _body(request)
    if b.get("state") not in FINDING_STATES:
        raise HTTPException(422, "estado no válido")
    if not _data().set_finding(str(b.get("conv") or ""), hid, b["state"]):
        raise HTTPException(404, "hallazgo no encontrado en esta conversación")
    return JSONResponse({"id": hid, "state": b["state"]})


def _worktree_state(t: dict) -> dict | None:
    if t["isolation"] != "worktree":
        return None
    if not t["work_folder"]:
        return {"active": False, "files": [], "clean": True}
    return {"active": True, "path": t["worktree"]["path"], **W.state(t["worktree"])}


@router.get("/threads/{tid}/review")
async def thread_review(tid: str) -> JSONResponse:
    t, e = await _thread_or_err(tid)
    if e:
        return e

    def build() -> dict:
        tree = _worktree_state(t)
        fid = t["work_folder"] if tree and tree["active"] and not tree.get("missing") else t["folder_id"]
        return {**R.overview(_versions(fid), _data(), conv_of(tid)), "folder": fid, "worktree": tree}
    return JSONResponse(await asyncio.to_thread(build))


def _busy_folder(fid: str) -> JSONResponse | None:
    from app.execution.folder_lease import busy_response, manager_for
    from app.platform_support import paths
    held = manager_for(paths.data_dir()).status(_root(fid))
    return busy_response(held, fid) if held is not None else None


@router.post("/threads/{tid}/worktree")
async def thread_worktree(request: Request, tid: str) -> JSONResponse:
    """`apply` lleva los cambios del hilo a tu carpeta (sin commit; se puede deshacer desde su Revisión) y quita la aislada.
    Si algo choca con lo que has editado, 409 y no se escribe nada. `discard` los tira."""
    t, e = await _thread_or_err(tid)
    if e:
        return e
    b = await _body(request)
    action = b.get("action")
    if action not in ("apply", "discard") or b.get("confirm") is not True:
        return _err(T.ThreadError("bad_action", 422))
    if t["job_id"]:
        return _err(T.ThreadError("busy", 409))
    if not t["work_folder"]:
        return _err(T.ThreadError("no_worktree", 409))
    result: dict = {}
    if action == "apply":
        if (held := _busy_folder(t["folder_id"])) is not None:
            return held
        result = await asyncio.to_thread(W.apply, t["worktree"], _root(t["folder_id"]), conv_of(tid), t["title"])
        if result["conflicts"] or result["outside"]:
            return JSONResponse(status_code=409, content={"error": True, "error_key": "thr.e_conflicts", **result})
    t = await asyncio.to_thread(W.release, _store(), t)
    return JSONResponse({"thread": t, **result})


@router.get("/threads/{tid}/files")
async def get_files(tid: str) -> JSONResponse:
    _, e = await _thread_or_err(tid)
    return e or JSONResponse({"paths": _data().pins(conv_of(tid))})


@router.put("/threads/{tid}/files")
async def put_files(request: Request, tid: str) -> JSONResponse:
    t, e = await _thread_or_err(tid)
    if e:
        return e
    from app.core.workspace import Workspace, WorkspaceError
    raw = (await _body(request)).get("paths")
    if not isinstance(raw, list) or not all(isinstance(p, str) for p in raw):
        return _err(T.ThreadError("bad_files", 422))
    ws = Workspace(root=_root(t["work_folder"] or t["folder_id"]))
    try:
        missing = [p for p in raw if not ws.exists(p)]
    except WorkspaceError:
        return _err(T.ThreadError("bad_files", 422))
    if missing:
        return _err(T.ThreadError("bad_files", 422))
    return JSONResponse({"paths": _data().set_pins(conv_of(tid), raw)})


@router.delete("/threads/{tid}")
async def delete_thread(request: Request, tid: str) -> JSONResponse:
    t, e = await _thread_or_err(tid)
    if e:
        return e
    if t["job_id"]:
        return _err(T.ThreadError("busy", 409))
    if t["work_folder"]:
        clean = await asyncio.to_thread(lambda: W.state(t["worktree"])["clean"])
        if not clean and (await _body(request)).get("confirm") is not True:
            return _err(T.ThreadError("unsaved", 409))
        await asyncio.to_thread(W.release, _store(), t)
    _store().delete(tid)
    _data().drop(conv_of(tid))
    return JSONResponse({"deleted": tid})


@router.put("/thread-settings")
async def thread_settings(request: Request) -> JSONResponse:
    n = (await _body(request)).get("parallel")
    if not isinstance(n, int) or isinstance(n, bool) or not 1 <= n <= T.MAX_PARALLEL:
        return _err(T.ThreadError("bad_parallel", 422))
    _data().set_setting("parallel", n)
    run = T.runner_for(request.app)
    run.kick()
    return JSONResponse(run.status())
