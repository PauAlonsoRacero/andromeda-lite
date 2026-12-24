"""skill_learning.py — aprendizaje de skills revisable (NEW-01, NEW-20, NEW-26, NEW-63). Nada se activa sin aprobación.

  GET  /api/skill-learning                         → propuestas, skills a prueba (con recomendación) y reglas del ciclo
  POST /api/skill-learning/propose                 → {conversations, consent: true, name?} propuestas desde ejecuciones repetidas
  POST /api/skill-learning/analyze                 → NEW-113 {conversations, consent: true}: crear / actualizar / sin cambio, con evidencia
  POST /api/skill-learning/proposals/{pid}/approve → {approved: true, body?, description?, authorize?, capability_ack?} → a prueba
  POST /api/skill-learning/proposals/{pid}/reject  → descarta (no se activa nunca)
  POST /api/skill-learning/repair                  → {skill_id, body?} propuesta de reparación de una skill propia que falla
  POST /api/skill-learning/trials/sweep            → cuenta usos desde las trazas; retira/caduca o marca «lista para promover»
  POST /api/skill-learning/trials/{sid}/feedback   → {ok, note?} corrección del usuario (pesa más)
  POST /api/skill-learning/trials/{sid}/promote    → {approved: true}
  POST /api/skill-learning/trials/{sid}/revert     → vuelve a la versión aprobada anterior
  POST /api/skill-learning/sessions                → {conversations, consent: true, focus?} sesión visible (NEW-63)
  GET  /api/skill-learning/sessions/{sid}          → estado y registro
  POST /api/skill-learning/sessions/{sid}/step | /steer {exclude?, focus?} | /stop
  GET  /api/skill-learning/usage                   → NEW-114 telemetría por skill (solo recuentos), fijadas y último job
  POST /api/skill-learning/usage/{sid}/feedback    → {ok, rating?} corrección/valoración sin texto
  POST /api/skill-learning/usage/{sid}/pin         → {pinned} una skill fijada no la toca nada automático
  POST /api/skill-learning/distill                 → {consent: true} job en la cola de fondo existente (o recordatorio)
  GET  /api/skill-learning/curation                → NEW-115 configuración, archivo y plan simulado de curación
  POST /api/skill-learning/curation                → {max_auto?, index_tokens?, min_learned?, apply?} ajusta y/o cura (informe)
  POST /api/skill-learning/archive/{entry}/restore → devuelve una skill archivada a su sitio
"""
from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.platform_support import paths as _paths

router = APIRouter()


def _err(status: int, key: str, detail=None) -> JSONResponse:
    c = {"error_key": key}
    if detail:
        c["problems"] = detail
    return JSONResponse(status_code=status, content=c)


_STATUS = {"err.learn_not_found": 404, "err.learn_approval": 403, "err.learn_consent": 403, "err.learn_quality": 422,
           "err.learn_capability": 409, "err.learn_state": 409, "err.learn_stale": 409}


def _fail(exc) -> JSONResponse:
    return _err(_STATUS.get(exc.key, 400), exc.key, exc.detail)


def _store():
    from app.skills.trial import LearningStore
    return LearningStore(_paths.data_dir() / "skill_learning.json")


def _reg(request: Request):
    return getattr(request.app.state, "skill_registry", None)


def _sessions(request: Request):
    from app.skills.learn_session import SessionManager
    m = getattr(request.app.state, "learning_sessions", None)
    if m is None:
        m = request.app.state.learning_sessions = SessionManager()
    return m


def _tools() -> set[str]:
    from app.skills import drafts
    return drafts.known_tool_names()


def _eventlog():
    from app.eventlog import get_eventlog
    return get_eventlog(_paths.data_dir())


async def _json(request: Request) -> dict:
    try:
        d = await request.json()
    except ValueError:
        d = None
    return d if isinstance(d, dict) else {}


def _current(reg):
    from app.skills.trial import skill_text
    return lambda name: skill_text(reg, name)


@router.get("")
async def overview(request: Request) -> JSONResponse:
    return JSONResponse(_store().view())


@router.post("/propose")
async def propose(request: Request) -> JSONResponse:
    from app.skills import from_runs
    b = await _json(request)
    reg = _reg(request)
    convs = [str(c) for c in (b.get("conversations") or []) if isinstance(c, str)]
    try:
        got = from_runs.collect(convs, chat_store=getattr(request.app.state, "chat_store", None), eventlog=_eventlog(),
                                consent=b.get("consent"))
    except PermissionError:
        return _err(403, "err.learn_consent")
    tools = _tools()
    props = from_runs.propose(got["runs"], name=str(b.get("name") or "")[:64], known_tools=tools, current=_current(reg))
    st = _store()
    entries = [st.add_proposal(p, known_tools=tools) for p in props]
    return JSONResponse({"proposals": entries, "read": got["read"], "skipped": got["skipped"], "redactions": got["redactions"],
                         "runs": len(got["runs"]), "usable": sum(1 for r in got["runs"] if not r.get("excluded")), "activated": False})


@router.post("/analyze")
async def analyze(request: Request) -> JSONResponse:
    """NEW-113: trayectorias de sesiones consentidas + catálogo → crear (2 sesiones), actualizar (1 fundamentada) o sin cambio."""
    from app.skills import from_runs, trajectory
    from app.skills.usage import UsageStore
    b = await _json(request)
    reg = _reg(request)
    convs = [str(c) for c in (b.get("conversations") or []) if isinstance(c, str)]
    try:
        got = from_runs.collect(convs, chat_store=getattr(request.app.state, "chat_store", None), eventlog=_eventlog(),
                                consent=b.get("consent"))
    except PermissionError:
        return _err(403, "err.learn_consent")
    tools, st = _tools(), _store()
    res = trajectory.analyze(got["runs"], trajectory.catalog_from(reg) if reg is not None else [], known_tools=tools,
                             pinned=UsageStore.beside(st.path).pins(), applied=st.fingerprints(), current=_current(reg))
    entries = [st.add_proposal(p, known_tools=tools, source="analyze") for p in res["proposals"]]
    return JSONResponse({"proposals": entries, "decisions": res["decisions"], "discarded": res["discarded"], "excluded": res["excluded"],
                         "read": got["read"], "skipped": got["skipped"], "redactions": got["redactions"], "runs": res["runs"],
                         "usable": res["usable"], "activated": False})


@router.post("/proposals/{pid}/approve")
async def approve(request: Request, pid: str) -> JSONResponse:
    from app.skills.trial import LearnError
    reg = _reg(request)
    if reg is None:
        return _err(503, "err.skills_unavailable")
    b = await _json(request)
    try:
        t = _store().approve(pid, reg, approved=b.get("approved"), known_tools=_tools(),
                             edits={k: b[k] for k in ("body", "description") if isinstance(b.get(k), str)},
                             authorize=[str(a) for a in (b.get("authorize") or []) if isinstance(a, str)],
                             capability_ack=b.get("capability_ack") is True,
                             op_id=str(b.get("op_id") or "")[:80] or None)
    except LearnError as exc:
        return _fail(exc)
    out = {"trial": t}
    cur = _curator()
    if t.get("kind") == "new" and not t.get("replayed") and cur.should_run(reg):     # NEW-115: al superar el mínimo de aprendidas
        out["curation"] = cur.curate(reg, _usage())
    return JSONResponse(out)


@router.post("/proposals/{pid}/reject")
async def reject(request: Request, pid: str) -> JSONResponse:
    from app.skills.trial import LearnError
    try:
        return JSONResponse({"proposal": _store().reject(pid)})
    except LearnError as exc:
        return _fail(exc)


@router.post("/repair")
async def repair(request: Request) -> JSONResponse:
    from app.skills import repair as rp
    from app.skills.from_runs import runs_from_events
    from app.skills.trial import skill_text
    reg = _reg(request)
    if reg is None:
        return _err(503, "err.skills_unavailable")
    b = await _json(request)
    sid = str(b.get("skill_id") or "")[:80]
    text = skill_text(reg, sid)
    if text is None:
        return _err(404, "err.learn_not_found")
    sk = reg.get(sid)
    runs = runs_from_events(_eventlog().recent(20000))
    corr = rp.correlate(sid, runs, text, since=rp.version_since(reg, sid))
    tools = _tools()
    res = rp.propose_repair(sid, base_body=sk.body, description=sk.description, allowed_tools=sk.allowed_tools, correlation=corr,
                            proposed_body=b.get("body") if isinstance(b.get("body"), str) else None, known_tools=tools)
    if not res["ok"]:
        return JSONResponse({"proposal": None, "reason": res["reason"], "advice": res.get("advice", ""), "correlation": corr})
    return JSONResponse({"proposal": _store().add_proposal(res, known_tools=tools, source="repair"), "correlation": corr})


@router.post("/trials/sweep")
async def sweep(request: Request) -> JSONResponse:
    reg = _reg(request)
    if reg is None:
        return _err(503, "err.skills_unavailable")
    from app.skills.from_runs import runs_from_events
    from app.skills.usage import UsageStore
    st, evs = _store(), _eventlog().recent(20000)
    UsageStore.beside(st.path).ingest(runs_from_events(evs))          # NEW-114: telemetría local (solo recuentos)
    return JSONResponse({"actions": st.sweep(reg, evs)})


@router.post("/trials/{sid}/feedback")
async def feedback(request: Request, sid: str) -> JSONResponse:
    from app.skills.trial import LearnError
    b = await _json(request)
    try:
        st = _store()
        t = st.feedback(sid, b.get("ok") is True, str(b.get("note") or ""))
    except LearnError as exc:
        return _fail(exc)
    from app.skills.usage import UsageStore
    UsageStore.beside(st.path).feedback(sid, ok=b.get("ok") is True)
    return JSONResponse({"trial": t})


@router.post("/trials/{sid}/promote")
async def promote(request: Request, sid: str) -> JSONResponse:
    from app.skills.trial import LearnError
    b = await _json(request)
    try:
        return JSONResponse({"trial": _store().promote(sid, approved=b.get("approved"))})
    except LearnError as exc:
        return _fail(exc)


@router.post("/trials/{sid}/revert")
async def revert(request: Request, sid: str) -> JSONResponse:
    from app.skills.trial import LearnError
    reg = _reg(request)
    if reg is None:
        return _err(503, "err.skills_unavailable")
    try:
        return JSONResponse({"trial": _store().revert(sid, reg)})
    except LearnError as exc:
        return _fail(exc)


# ── NEW-63: sesión visible ───────────────────────────────────────────────────────────────────────────────────────
@router.post("/sessions")
async def session_start(request: Request) -> JSONResponse:
    from app.skills.trial import LearnError
    b = await _json(request)
    try:
        return JSONResponse(_sessions(request).start([str(c) for c in (b.get("conversations") or []) if isinstance(c, str)],
                                                     consent=b.get("consent"), focus=str(b.get("focus") or "")))
    except LearnError as exc:
        return _fail(exc)


@router.get("/sessions/{sid}")
async def session_view(request: Request, sid: str) -> JSONResponse:
    from app.skills.trial import LearnError
    try:
        return JSONResponse(_sessions(request).view(sid))
    except LearnError as exc:
        return _fail(exc)


@router.post("/sessions/{sid}/step")
async def session_step(request: Request, sid: str) -> JSONResponse:
    from app.skills.trial import LearnError
    reg = _reg(request)
    try:
        return JSONResponse(_sessions(request).step(sid, chat_store=getattr(request.app.state, "chat_store", None), eventlog=_eventlog(),
                                                    store=_store(), known_tools=_tools(), current=_current(reg)))
    except LearnError as exc:
        return _fail(exc)


@router.post("/sessions/{sid}/steer")
async def session_steer(request: Request, sid: str) -> JSONResponse:
    from app.skills.trial import LearnError
    b = await _json(request)
    try:
        return JSONResponse(_sessions(request).steer(sid, exclude=[str(c) for c in (b.get("exclude") or []) if isinstance(c, str)],
                                                     focus=b.get("focus") if isinstance(b.get("focus"), str) else None))
    except LearnError as exc:
        return _fail(exc)


@router.post("/sessions/{sid}/stop")
async def session_stop(request: Request, sid: str) -> JSONResponse:
    from app.skills.trial import LearnError
    try:
        return JSONResponse(_sessions(request).stop(sid))
    except LearnError as exc:
        return _fail(exc)


# ── NEW-114: telemetría por skill, fijado y destilación en la cola existente ────────────────────────────────────────
def _usage():
    from app.skills.usage import UsageStore
    return UsageStore.beside(_store().path)


@router.get("/usage")
async def usage_view(request: Request) -> JSONResponse:
    v = _usage().view()
    v["distill"] = dict(getattr(request.app.state, "skill_distill", None) or {})
    return JSONResponse(v)


@router.post("/usage/{sid}/feedback")
async def usage_feedback(request: Request, sid: str) -> JSONResponse:
    b = await _json(request)
    reg = _reg(request)
    if reg is None or reg.get(sid) is None:
        return _err(404, "err.learn_not_found")
    r = b.get("rating")
    return JSONResponse({"usage": _usage().feedback(sid, ok=b.get("ok") is True, rating=r if isinstance(r, int) else None)})


@router.post("/usage/{sid}/pin")
async def usage_pin(request: Request, sid: str) -> JSONResponse:
    b = await _json(request)
    reg = _reg(request)
    if reg is None or reg.get(sid) is None:
        return _err(404, "err.learn_not_found")
    return JSONResponse({"pins": _usage().pin(sid, b.get("pinned") is True)})


@router.post("/distill")
async def distill(request: Request) -> JSONResponse:
    """Opcional y con consentimiento. Un job en la cola de fondo existente (`BUDGET` + `background.spawn`), nunca un daemon: si cede
    ante lo interactivo o ya hay uno, no se lanza y se devuelve `reminder` para recordarlo en el turno."""
    import asyncio
    import time
    import uuid
    b = await _json(request)
    if b.get("consent") is not True:
        return _err(403, "err.learn_consent")
    reg = _reg(request)
    if reg is None:
        return _err(503, "err.skills_unavailable")
    from app.core import background
    from app.core.resource_budget import BUDGET
    lease = BUDGET.try_background("skills_distill")
    if lease is None:
        return JSONResponse({"started": False, "reminder": True, "reason": BUDGET.background_blocked("skills_distill") or "limite_de_concurrencia"})
    from app.skills.from_runs import runs_from_events
    from app.skills.usage import distill as _distill
    st, us, tools = _store(), _usage(), _tools()
    job = {"id": uuid.uuid4().hex[:12], "state": "running", "started": time.time()}
    request.app.state.skill_distill = job

    async def _run():
        try:
            runs = runs_from_events(_eventlog().recent(20000))
            res = await asyncio.to_thread(_distill, reg, us, st, runs, known_tools=tools)
            job.update(state="done", proposals=[e["id"] for e in res["proposals"]], skipped=res["skipped"], finished=time.time())
        except Exception as exc:                          # noqa: BLE001 — un trabajo de fondo nunca tumba la app
            job.update(state="error", error=type(exc).__name__, finished=time.time())
        finally:
            lease.release()

    background.spawn(_run(), name="skills-distill")
    return JSONResponse({"started": True, "job": dict(job)})


# ── NEW-115: curación y presupuesto del índice ──────────────────────────────────────────────────────────────────────
def _curator():
    from app.skills.curation import Curator
    return Curator(_paths.data_dir())


@router.get("/curation")
async def curation_view(request: Request) -> JSONResponse:
    """Configuración, archivo y un PLAN (simulado, no mueve nada) de lo que haría la curación ahora."""
    reg = _reg(request)
    if reg is None:
        return _err(503, "err.skills_unavailable")
    cur = _curator()
    return JSONResponse({"config": cur.config(), "archive": cur.archive_list(), "plan": cur.curate(reg, _usage(), apply=False, force=True)})


@router.post("/curation")
async def curation_run(request: Request) -> JSONResponse:
    """{max_auto?, index_tokens?, min_learned?} ajusta la configuración; {apply: true} ejecuta la curación (archivar = mover)."""
    from app.skills.curation import CurationError
    reg = _reg(request)
    if reg is None:
        return _err(503, "err.skills_unavailable")
    b = await _json(request)
    cur = _curator()
    try:
        cfg = cur.set_config(**{k: b.get(k) for k in ("max_auto", "index_tokens", "min_learned") if k in b})
    except CurationError as exc:
        return _err(422, exc.key)
    rep = cur.curate(reg, _usage(), apply=b.get("apply") is True, force=True)
    return JSONResponse({"config": cfg, "report": rep})


@router.post("/archive/{entry}/restore")
async def archive_restore(request: Request, entry: str) -> JSONResponse:
    from app.skills.curation import CurationError
    reg = _reg(request)
    if reg is None:
        return _err(503, "err.skills_unavailable")
    try:
        return JSONResponse({"restored": _curator().restore(reg, entry)})
    except CurationError as exc:
        return _err(404 if exc.key == "err.learn_not_found" else 409, exc.key)
