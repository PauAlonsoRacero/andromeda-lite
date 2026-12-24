"""routes/learning.py — NEW-27: repositorio git LOCAL de aprendizaje con ramas por ejecución y curación (sin push).

GET  /api/learning/{scope}                          → estado: commits de main, propuestas (abiertas, fusionadas, rechazadas)
POST /api/learning/{scope}/init                     → crea el repositorio (idempotente)
POST /api/learning/{scope}/runs {run_id?}           → rama `run/<id>` y worktree propio desde main
PUT  /api/learning/{scope}/runs/{run_id}/files {files: {ruta: texto|null}, message} → commit en la rama de la ejecución
POST /api/learning/{scope}/runs/{run_id}/snapshot {skill?, workflow?} → exporta una skill (zip portable) o un workflow a la rama
GET  /api/learning/{scope}/runs/{run_id}/diff       → diff main...rama (lo que se revisa)
POST /api/learning/{scope}/runs/{run_id}/approve    → fusiona a main tras revisión (conflicto → 409, main intacta)
POST /api/learning/{scope}/runs/{run_id}/reject     → rama a rejected/<id>; main intacta
POST /api/learning/{scope}/revert {commit}          → commit inverso en main
GET  /api/learning/{scope}/file?path=&ref=main      → contenido aprobado de un archivo
POST /api/learning/{scope}/import {path}            → clona un repositorio LOCAL sin hooks ni remoto

`scope` = `user` o `project-<id>`. No hay ninguna operación de red ni de «push».
"""
from __future__ import annotations

import asyncio
import io
import uuid
import zipfile

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.skills.learning_git import LearningError, LearningRepo

router = APIRouter()


def _data_dir():
    from app.routes.agent import _data_dir as dd
    return dd()


_GRUPO = {"learn_bad_scope": "learn_bad_request", "learn_bad_run": "learn_bad_request", "learn_bad_files": "learn_bad_request",
          "learn_bad_path": "learn_bad_request", "learn_bad_commit": "learn_bad_request", "learn_no_changes": "learn_bad_request",
          "learn_no_git": "learn_unavailable", "learn_no_repo": "learn_unavailable", "learn_no_run": "learn_unavailable",
          "learn_not_repo": "learn_unavailable", "learn_run_exists": "learn_conflict", "learn_repo_exists": "learn_conflict",
          "learn_git": "learn_conflict"}


def _err(code: str, status: int, **extra) -> JSONResponse:
    """Código detallado en `error`; clave i18n agrupada en `error_key`."""
    return JSONResponse(status_code=status, content={"error_key": f"err.{_GRUPO.get(code, code)}", "error": code, **extra})


async def _body(request: Request) -> dict:
    try:
        b = await request.json()
    except ValueError:
        return {}
    return b if isinstance(b, dict) else {}


async def _do(scope: str, fn, *a):
    try:
        repo = LearningRepo(_data_dir(), scope)
        return await asyncio.to_thread(fn, repo, *a), None
    except LearningError as exc:
        return None, _err(exc.code, exc.status, **({"detail": exc.detail} if exc.detail else {}))


@router.get("/{scope}")
async def status(scope: str) -> JSONResponse:
    r, err = await _do(scope, lambda repo: repo.status())
    return err or JSONResponse(r)


@router.post("/{scope}/init")
async def init(scope: str) -> JSONResponse:
    r, err = await _do(scope, lambda repo: repo.init())
    return err or JSONResponse(r)


@router.post("/{scope}/runs")
async def start(scope: str, request: Request) -> JSONResponse:
    b = await _body(request)
    rid = str(b.get("run_id") or uuid.uuid4().hex[:12])
    r, err = await _do(scope, lambda repo: repo.start_run(rid))
    return err or JSONResponse({"run_id": rid, "branch": f"run/{rid}"})


@router.put("/{scope}/runs/{run_id}/files")
async def files(scope: str, run_id: str, request: Request) -> JSONResponse:
    b = await _body(request)
    r, err = await _do(scope, lambda repo: repo.propose(run_id, b.get("files"), str(b.get("message") or "")))
    return err or JSONResponse({"commit": r})


def _skill_files(request: Request, skill_id: str) -> dict:
    reg = getattr(request.app.state, "skill_registry", None)
    if reg is None:
        raise LearningError("not_found", 404)
    try:
        data = reg.export_zip(skill_id)                       # misma exportación portable que /api/skills/{id}/export (NEW-40)
    except KeyError:
        raise LearningError("not_found", 404) from None
    except ValueError as exc:
        raise LearningError("learn_bad_files", 422, str(exc)) from exc
    out = {}
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for n in z.namelist():
            if n.endswith("/"):
                continue
            try:
                out[f"skills/{skill_id}/{n.split('/', 1)[1] if '/' in n else n}"] = z.read(n).decode("utf-8")
            except UnicodeDecodeError:
                continue                                       # binarios: no se versionan aquí
    return out


@router.post("/{scope}/runs/{run_id}/snapshot")
async def snapshot(scope: str, run_id: str, request: Request) -> JSONResponse:
    b = await _body(request)
    try:
        if b.get("skill"):
            fs, what = _skill_files(request, str(b["skill"])), f"skill {b['skill']}"
        elif b.get("workflow"):
            import json

            from app.skills.workflow_store import WorkflowStore
            rec = WorkflowStore(_data_dir()).get(str(b["workflow"]))
            v = WorkflowStore.version(rec) if rec else None
            if v is None:
                raise LearningError("not_found", 404)
            fs = {f"workflows/{rec['id']}.json": json.dumps(v["definition"], ensure_ascii=False, indent=1, sort_keys=True) + "\n"}
            what = f"workflow {rec['id']} v{v['version']}"
        else:
            raise LearningError("learn_bad_files")
    except LearningError as exc:
        return _err(exc.code, exc.status)
    r, err = await _do(scope, lambda repo: repo.propose(run_id, fs, f"Propuesta: {what}"))
    return err or JSONResponse({"commit": r, "files": sorted(fs)})


@router.get("/{scope}/runs/{run_id}/diff")
async def diff(scope: str, run_id: str) -> JSONResponse:
    r, err = await _do(scope, lambda repo: repo.diff(run_id))
    return err or JSONResponse({"diff": r})


@router.post("/{scope}/runs/{run_id}/approve")
async def approve(scope: str, run_id: str) -> JSONResponse:
    r, err = await _do(scope, lambda repo: repo.approve(run_id))
    return err or JSONResponse({"head": r})


@router.post("/{scope}/runs/{run_id}/reject")
async def reject(scope: str, run_id: str) -> JSONResponse:
    r, err = await _do(scope, lambda repo: repo.reject(run_id))
    return err or JSONResponse({"rejected": True})


@router.post("/{scope}/revert")
async def revert(scope: str, request: Request) -> JSONResponse:
    b = await _body(request)
    r, err = await _do(scope, lambda repo: repo.revert(str(b.get("commit") or "")))
    return err or JSONResponse({"head": r})


@router.get("/{scope}/file")
async def read_file(scope: str, path: str = "", ref: str = "main") -> JSONResponse:
    r, err = await _do(scope, lambda repo: repo.read(path, ref))
    if err:
        return err
    return _err("not_found", 404) if r is None else JSONResponse({"path": path, "ref": ref, "content": r})


@router.post("/{scope}/import")
async def import_repo(scope: str, request: Request) -> JSONResponse:
    b = await _body(request)
    r, err = await _do(scope, lambda repo: repo.import_from(str(b.get("path") or "")))
    return err or JSONResponse(r)
