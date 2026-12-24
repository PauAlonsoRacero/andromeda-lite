"""routes/workflows.py — NEW-25 (workflows tipados), NEW-28 (ahorro medido) y NEW-52 (editor visual: mismo formato y motor).

GET  /api/workflows                       → workflows con su versión activa, la última y si siguen siendo válidos
GET  /api/workflows/savings[?subject=]    → NEW-28: informe de ahorro (medido/estimado/desconocido) por workflow o skill
POST /api/workflows/check {definition}    → validación del editor (sin guardar nada)
POST /api/workflows/simulate {definition|id, inputs, version?} → simulación SIN efectos (mismo motor, dry_run)
POST /api/workflows/propose {skill, min_runs?} → propone un workflow a partir de las trazas de ejecuciones con éxito de la skill
GET  /api/workflows/{id}                  → versiones, validación, ejecuciones y ahorro
PUT  /api/workflows/{id} {definition, origin?} → nueva versión en borrador (editor visual o texto)
POST /api/workflows/{id}/validate {version?} → contrasta la versión con las ejecuciones reales registradas
POST /api/workflows/{id}/approve {version}   → la persona la activa (exige validación vigente)
POST /api/workflows/{id}/reject {version}
POST /api/workflows/{id}/rollback {version}  → vuelve a una versión que ya fue aprobada
POST /api/workflows/{id}/run {inputs, approvals?, model?} → ejecuta la versión activa con los permisos normales del agente
GET  /api/workflows/{id}/runs
POST /api/workflows/{id}/runs/{run_id}/rerun {approvals?, model?}

Congelar pasos no concede autoridad: una herramienta que pide confirmación devuelve 409 `needs_approval` con su huella, y solo
se acepta una huella que este servidor haya MOSTRADO antes para este workflow.
"""
from __future__ import annotations

import os
import time
from collections import OrderedDict

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.skills import reuse_savings as rs
from app.skills import workflows as wf
from app.skills.workflow_store import StoreError, WorkflowStore

router = APIRouter()
_SHOWN: OrderedDict[str, OrderedDict[str, float]] = OrderedDict()
_SHOWN_MAX = 200
_SHOWN_WORKFLOWS = 512
_SHOWN_TTL = 900


def _shown(wid: str) -> OrderedDict[str, float]:
    entries = _SHOWN.get(wid)
    if entries is None:
        return OrderedDict()
    now = time.monotonic()
    while entries and next(iter(entries.values())) <= now:
        entries.popitem(last=False)
    if entries:
        _SHOWN.move_to_end(wid)
    else:
        _SHOWN.pop(wid, None)
    return entries


def _data_dir():
    from app.platform_support.paths import data_dir as dd
    return dd()


def _store() -> WorkflowStore:
    return WorkflowStore(_data_dir())


def _registry():
    from app.control_plane.tool_registry import build_registry
    return build_registry()


# Código detallado en `error`; clave i18n agrupada en `error_key` (menos textos por idioma, mismo significado para la persona)
_GRUPO = {"wf_never_approved": "wf_not_validated", "wf_not_active": "wf_not_validated", "wf_unknown_tool": "wf_invalid",
          "wf_skill_required": "wf_bad_request", "wf_version_required": "wf_bad_request", "wf_id_mismatch": "wf_bad_request",
          "wf_bad_id": "wf_bad_request", "wf_bad_origin": "wf_bad_request", "wf_human_only": "wf_bad_request",
          "wf_active": "wf_bad_request"}


def _err(key: str, status: int, **extra) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error_key": f"err.{_GRUPO.get(key, key)}", "error": key, **extra})


async def _body(request: Request) -> dict | None:
    try:
        b = await request.json()
    except ValueError:
        return None
    return b if isinstance(b, dict) else None


def _min_runs(b: dict) -> int:
    try:
        n = int(b.get("min_runs") or os.environ.get("ANDROMEDA_WORKFLOW_MIN_RUNS") or wf.DEFAULT_MIN_RUNS)
    except (TypeError, ValueError):
        n = wf.DEFAULT_MIN_RUNS
    return max(2, min(n, 50))


def _summary(rec: dict, reg) -> dict:
    act = WorkflowStore.active(rec)
    last = WorkflowStore.version(rec)
    ref = act or last
    probs = wf.check_tools(ref["definition"], reg) if ref else []
    missing = [n for n in wf.tools_used(ref["definition"]) if reg.get(n) is None] if ref else []
    return {"id": rec["id"], "name": (ref or {}).get("definition", {}).get("name", rec["id"]),
            "skill": (ref or {}).get("definition", {}).get("skill"), "active": rec.get("active"),
            "latest": last["version"] if last else None, "latest_status": last["status"] if last else None,
            "valid": not probs and not missing, "invalid_reasons": probs + [{"code": "unknown_tool", "step": "", "detail": n} for n in missing]}


def _runs_for(skill: str) -> list[dict]:
    from app.eventlog import get_eventlog
    evs = get_eventlog(_data_dir()).scan(("skill_load", "skill_run", "tool_call_finished", "llm_call", "state_change", "policy_denied"))
    return wf.collect_runs(evs, skill)


@router.get("")
def list_workflows() -> JSONResponse:
    reg = _registry()
    return JSONResponse({"workflows": [_summary(r, reg) for r in _store().list()]})


@router.get("/savings")
def savings(subject: str = "") -> JSONResponse:
    return JSONResponse(rs.report(_data_dir(), subject or None))


@router.post("/check")
async def check(request: Request) -> JSONResponse:
    b = await _body(request)
    if b is None or not isinstance(b.get("definition"), dict):
        return _err("bad_json", 400)
    reg = _registry()
    d = {**b["definition"], "tools": wf.freeze_tools(b["definition"], reg)}   # borrador del editor: como lo congelaría PUT
    probs = wf.validate(d, reg)
    return JSONResponse({"ok": not probs, "problems": probs, "digest": wf.digest(d), "frozen_tools": wf.freeze_tools(d, reg)})


@router.post("/simulate")
async def simulate(request: Request) -> JSONResponse:
    b = await _body(request)
    if b is None:
        return _err("bad_json", 400)
    d = b.get("definition")
    reg = _registry()
    if isinstance(d, dict):
        d = {**d, "tools": wf.freeze_tools(d, reg)}
    else:
        try:
            rec = _store().get(str(b.get("id") or "")) if b.get("id") else None
        except StoreError as exc:
            return _err(exc.code, exc.status)
        v = WorkflowStore.version(rec, b.get("version")) if rec else None
        if v is None:
            return _err("not_found", 404)
        d = v["definition"]
    inputs = b.get("inputs") if isinstance(b.get("inputs"), dict) else {}
    from app.agent.permissions import PermissionEngine
    from app.core.workspace import Workspace, get_workspace_root
    engine = PermissionEngine(reg, Workspace(root=get_workspace_root()), mode="ask")   # solo para ENSEÑAR qué se preguntaría
    res = await wf.execute(d, inputs, registry=reg, engine=engine, dry_run=True)       # sin contexto: ninguna herramienta se ejecuta
    return JSONResponse(res)


@router.post("/propose")
async def propose(request: Request) -> JSONResponse:
    b = await _body(request)
    if b is None or not str(b.get("skill") or "").strip():
        return _err("wf_skill_required", 400)
    skill = str(b["skill"]).strip()[:120]
    t0 = time.perf_counter()
    runs = _runs_for(skill)
    reg = _registry()
    desc = ""
    sreg = getattr(request.app.state, "skill_registry", None)
    if sreg is not None and sreg.get(skill) is not None:
        desc = str(sreg.get(skill).description or "")[:200]
    try:
        d = wf.propose(skill, runs, reg, min_runs=_min_runs(b), description=desc)
    except wf.WorkflowError as exc:
        return _err("wf_" + exc.code, 422, detail=exc.detail, runs=len(runs), successful=sum(1 for r in runs if r["ok"]))
    v = _store().save(d, origin="traces", note=f"{len(d['provenance']['runs'])} ejecuciones")
    subj = f"workflow:{d['id']}"
    for r in runs:                                     # NEW-28: las ejecuciones sin workflow son la línea base (medida)
        if (r["session"], r["run_id"]) in {tuple(x) for x in d["provenance"]["runs"]}:
            rs.record(_data_dir(), subject=subj, task_id=f"{r['session']}:{r['run_id']}", mode="baseline", phase="execute",
                      tokens=(r["tokens_in"] + r["tokens_out"]) if r["tokens_measured"] else None, ms=r["ms"])
    rs.record(_data_dir(), subject=subj, task_id=f"propose:v{v['version']}", mode="reuse", phase="learn", tokens=0,
              ms=round((time.perf_counter() - t0) * 1000, 1))
    return JSONResponse({"workflow": d["id"], "version": v, "runs": len(runs)})


@router.get("/{wid}")
def detail(wid: str) -> JSONResponse:
    try:
        rec = _store().get(wid)
    except StoreError as exc:
        return _err(exc.code, exc.status)
    if rec is None:
        return _err("not_found", 404)
    reg = _registry()
    return JSONResponse({**rec, "summary": _summary(rec, reg), "runs": _store().runs(wid, 30),
                         "savings": rs.subject_report(_data_dir(), f"workflow:{wid}")})


@router.put("/{wid}")
async def save(wid: str, request: Request) -> JSONResponse:
    b = await _body(request)
    if b is None or not isinstance(b.get("definition"), dict):
        return _err("bad_json", 400)
    d = dict(b["definition"])
    if d.get("id") != wid:
        return _err("wf_id_mismatch", 400)
    origin = b.get("origin") if b.get("origin") in ("editor", "text") else "editor"
    reg = _registry()
    d["tools"] = wf.freeze_tools(d, reg)          # se congela el esquema de las herramientas que la persona eligió
    probs = wf.validate(d, reg)
    if probs:
        return _err("wf_invalid", 422, problems=probs)
    try:
        prev = _store().get(wid)
        if prev and WorkflowStore.version(prev) and "provenance" in WorkflowStore.version(prev)["definition"] and "provenance" not in d:
            d["provenance"] = WorkflowStore.version(prev)["definition"]["provenance"]
        v = _store().save(d, origin=origin, note=str(b.get("note") or ""))
    except StoreError as exc:
        return _err(exc.code, exc.status)
    return JSONResponse({"version": v})


def _pick(wid: str, b: dict):
    rec = _store().get(wid)
    if rec is None:
        return None, None, _err("not_found", 404)
    n = b.get("version")
    v = WorkflowStore.version(rec, int(n)) if isinstance(n, int) else WorkflowStore.version(rec)
    if v is None:
        return rec, None, _err("not_found", 404)
    return rec, v, None


@router.post("/{wid}/validate")
async def validate_version(wid: str, request: Request) -> JSONResponse:
    b = await _body(request) or {}
    try:
        rec, v, err = _pick(wid, b)
    except StoreError as exc:
        return _err(exc.code, exc.status)
    if err:
        return err
    t0 = time.perf_counter()
    reg = _registry()
    d = v["definition"]
    probs = wf.validate(d, reg)
    if probs:
        res = {"ok": False, "checked": 0, "mismatches": [], "problems": probs}
    elif v["origin"] == "traces" or (d.get("provenance") or {}).get("runs"):
        res = await wf.validate_against_runs(d, _runs_for(str((d.get("provenance") or {}).get("skill") or d.get("skill") or "")), reg)
    else:                                              # creado en el editor: no hay ejecuciones con las que comparar
        sim = await wf.execute(d, b.get("inputs") if isinstance(b.get("inputs"), dict) else {}, registry=reg, dry_run=True)
        res = {"ok": sim["status"] == "done", "checked": 0, "mismatches": [], "simulation": sim["status"],
               "problems": sim.get("problems") or [], "reason": "no_runs_editor"}
    v = _store().set_validation(wid, v["version"], res)
    rs.record(_data_dir(), subject=f"workflow:{wid}", task_id=f"validate:v{v['version']}", mode="reuse", phase="evaluate", tokens=0,
              ms=round((time.perf_counter() - t0) * 1000, 1))
    return JSONResponse({"version": v, "validation": res}, status_code=200 if res.get("ok") else 422)


@router.post("/{wid}/approve")
async def approve(wid: str, request: Request) -> JSONResponse:
    b = await _body(request) or {}
    if not isinstance(b.get("version"), int):
        return _err("wf_version_required", 400)
    try:
        rec, v, err = _pick(wid, b)
        if err:
            return err
        bad = wf.check_tools(v["definition"], _registry())
        if bad:
            return _err("wf_invalid", 409, problems=bad)
        v = _store().approve(wid, v["version"], approved_by="human")
    except StoreError as exc:
        return _err(exc.code, exc.status)
    rep = rs.subject_report(_data_dir(), f"workflow:{wid}")
    return JSONResponse({"version": v, "savings": rep, "advice": (rep or {}).get("recommendation", "insufficient_data")})


@router.post("/{wid}/reject")
async def reject(wid: str, request: Request) -> JSONResponse:
    b = await _body(request) or {}
    if not isinstance(b.get("version"), int):
        return _err("wf_version_required", 400)
    try:
        return JSONResponse({"version": _store().reject(wid, b["version"])})
    except StoreError as exc:
        return _err(exc.code, exc.status)


@router.post("/{wid}/rollback")
async def rollback(wid: str, request: Request) -> JSONResponse:
    b = await _body(request) or {}
    if not isinstance(b.get("version"), int):
        return _err("wf_version_required", 400)
    try:
        rec, v, err = _pick(wid, b)
        if err:
            return err
        bad = wf.check_tools(v["definition"], _registry())
        if bad:
            return _err("wf_invalid", 409, problems=bad)
        return JSONResponse({"version": _store().rollback(wid, b["version"])})
    except StoreError as exc:
        return _err(exc.code, exc.status)


def _agent_fn(request: Request, model: str):
    if not model:
        return None
    from app.agent.ollama_chat import make_chat
    base = request.app.state.settings.ollama_base_url
    chat = make_chat(base, model, options={"temperature": 0, "num_ctx": 4096}, timeout=wf.MAX_TIMEOUT_S)

    async def run(prompt: str, timeout: float) -> dict:
        r = await chat([{"role": "user", "content": prompt}], {})
        u = r.usage or {}
        return {"text": r.content or "", "tokens_in": u.get("prompt_eval_count"), "tokens_out": u.get("eval_count")}
    return run


async def _execute(request: Request, wid: str, inputs: dict, b: dict) -> JSONResponse:
    try:
        rec = _store().get(wid)
    except StoreError as exc:
        return _err(exc.code, exc.status)
    if rec is None:
        return _err("not_found", 404)
    v = WorkflowStore.active(rec)
    if v is None:
        return _err("wf_not_active", 409)
    reg = _registry()
    d = v["definition"]
    bad = wf.validate(d, reg)
    if bad:                                                  # p. ej. una herramienta cambió de esquema: hay que revisarlo
        return _err("wf_invalid", 409, problems=bad)
    from app.agent.permissions import PermissionEngine
    from app.execution.tools import ToolContext
    from app.core.workspace import Workspace, get_workspace_root
    from app.agent.policy import PolicyStore
    ws = Workspace(root=get_workspace_root())
    ctx = ToolContext(workspace=ws, extra={"data_dir": _data_dir(), "conv_id": f"workflow:{wid}"})
    engine = PermissionEngine(reg, ws, mode="ask", policy=PolicyStore(_data_dir() / "policies.json").get(ws.root))
    shown = _shown(wid)
    approvals = {a for a in (b.get("approvals") or []) if isinstance(a, str) and a in shown}
    agent = _agent_fn(request, str(b.get("model") or ""))
    resume = b.get("checkpoint") if isinstance(b.get("checkpoint"), dict) else None      # CC-14: lo devolvió una ejecución anterior (409/422)
    res = await wf.execute(d, inputs, registry=reg, ctx=ctx, engine=engine, agent=agent, approvals=approvals, resume=resume,
                           retry_unknown=bool(b.get("retry_unknown")))
    res["progress"] = wf.progress(d, res.get("checkpoint"), res["status"], res.get("error"))
    res["estimate"] = wf.estimate(d, inputs)
    if res["status"] == "needs_approval":
        entries = _shown(wid)
        expires = time.monotonic() + _SHOWN_TTL
        for item in res["pending"]:
            fingerprint = item["fingerprint"]
            entries[fingerprint] = expires
            entries.move_to_end(fingerprint)
        while len(entries) > _SHOWN_MAX:
            entries.popitem(last=False)
        _SHOWN[wid] = entries
        _SHOWN.move_to_end(wid)
        if len(_SHOWN) > _SHOWN_WORKFLOWS:
            _SHOWN.popitem(last=False)
        return JSONResponse(status_code=409, content={"error_key": "err.wf_needs_approval", **res})
    if res["status"] == "needs_model":
        return _err("wf_model_required", 409, step=(res.get("error") or {}).get("step"))
    if res["status"] == "bad_inputs":
        return _err("wf_bad_inputs", 422, problems=res.get("problems"))
    run = _store().record_run(wid, v["version"], inputs, res)
    if res["status"] == "done":                             # NEW-28: coste medido de reutilizar (tokens solo si el modelo los dio)
        ag = [e for e in res["trace"] if e["type"] == "agent"]
        medido = all(isinstance(e.get("tokens_in"), int) and isinstance(e.get("tokens_out"), int) for e in ag)
        rs.record(_data_dir(), subject=f"workflow:{wid}", task_id=run["run_id"], mode="reuse", phase="execute",
                  tokens=(res["metrics"]["tokens_in"] + res["metrics"]["tokens_out"]) if medido else None, ms=res["metrics"]["ms"])
    entries = _shown(wid)
    for p in res["pending"]:
        entries.pop(p["fingerprint"], None)
    if not entries:
        _SHOWN.pop(wid, None)
    return JSONResponse({**res, "run_id": run["run_id"], "version": v["version"]}, status_code=200 if res["status"] == "done" else 422)


@router.post("/{wid}/run")
async def run(wid: str, request: Request) -> JSONResponse:
    b = await _body(request)
    if b is None:
        return _err("bad_json", 400)
    return await _execute(request, wid, b.get("inputs") if isinstance(b.get("inputs"), dict) else {}, b)


@router.get("/{wid}/runs")
def runs(wid: str, limit: int = 50) -> JSONResponse:
    try:
        return JSONResponse({"runs": _store().runs(wid, max(1, min(limit, 500)))})
    except StoreError as exc:
        return _err(exc.code, exc.status)


@router.post("/{wid}/runs/{run_id}/rerun")
async def rerun(wid: str, run_id: str, request: Request) -> JSONResponse:
    b = await _body(request) or {}
    try:
        prev = _store().run(wid, run_id)
    except StoreError as exc:
        return _err(exc.code, exc.status)
    if prev is None:
        return _err("not_found", 404)
    if b.get("resume") and isinstance(prev.get("checkpoint"), dict):          # CC-14: reanudar = no repetir pasos completos
        b = {**b, "checkpoint": prev["checkpoint"]}
    return await _execute(request, wid, prev.get("inputs") or {}, b)


@router.post("/{wid}/estimate")
async def estimate(wid: str, request: Request) -> JSONResponse:
    """CC-14: guía de tamaño (llamadas al modelo en serie) antes de ejecutar."""
    b = await _body(request) or {}
    try:
        rec = _store().get(wid)
    except StoreError as exc:
        return _err(exc.code, exc.status)
    v = WorkflowStore.active(rec) if rec else None
    if v is None:
        return _err("not_found" if rec is None else "wf_not_active", 404 if rec is None else 409)
    return JSONResponse(wf.estimate(v["definition"], b.get("inputs") if isinstance(b.get("inputs"), dict) else {}))
