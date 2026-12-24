"""capabilities.py — /api/capabilities: estado, simulación de decisiones, registro de decisiones, banco de evaluación y veredictos.

Solo lectura salvo `feedback` (veredicto del usuario sobre una capacidad). Nunca ejecuta capacidades ni instala nada."""
from __future__ import annotations

import json
from dataclasses import asdict

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.capabilities import agent_hook as ah
from app.capabilities import evalbench
from app.platform_support import paths as _paths
from app.ollama_resolver import ollama_url

router = APIRouter()


def _hub(request: Request):
    return ah.hub_for(request.app, _paths.data_dir())


def _sync(request: Request, hub) -> None:
    sk = getattr(request.app.state, "skill_registry", None)
    hub.sync_registry(skills=list(sk.skills.values()) if sk is not None else [])


@router.get("")
async def status(request: Request) -> JSONResponse:
    hub = _hub(request)
    _sync(request, hub)
    caps = hub.registry.all()
    return JSONResponse({"enabled": ah.enabled(), "total": len(caps), "searchable": len(hub.registry.searchable()), "last_error": hub.last_error,
                         "embedder": hub._emb[1].key if hub._emb[1] else "bm25", "thresholds": hub.thresholds(),
                         "capabilities": [{"id": c.id, "kind": c.kind, "name": c.name, "risk": c.risk, "trust": c.trust, "enabled": c.enabled,
                                           "searchable": c.searchable(), "state": hub.feedback.state(c.id)} for c in caps]})


@router.post("/route")
async def route(request: Request) -> JSONResponse:
    """Simulación: qué decidiría el enrutador para una consulta (no ejecuta nada, no registra la consulta)."""
    body = await request.json()
    hub = _hub(request)
    _sync(request, hub)
    base = str(body.get("base") or ollama_url(getattr(request.app.state, "settings", None)))
    d = await hub.decide(base, str(body.get("query") or ""), incognito=True, project=str(body.get("project_id") or ""))
    return JSONResponse(d.as_dict())


@router.get("/decisions")
async def decisions(request: Request, limit: int = 50) -> JSONResponse:
    f = _hub(request).dir / "decisions.jsonl"
    rows = []
    if f.exists():
        for line in f.read_text(encoding="utf-8").splitlines()[-max(1, min(limit, 500)):]:
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
    return JSONResponse({"decisions": rows})


@router.post("/bench")
async def bench(request: Request) -> JSONResponse:
    """Banco de evaluación con casos del cuerpo: {cases:[{query, expected, partition, risk, source, group}]}. Devuelve métricas con intervalos."""
    body = await request.json()
    hub = _hub(request)
    _sync(request, hub)
    base = str(body.get("base") or ollama_url(getattr(request.app.state, "settings", None)))
    cases = [evalbench.Case(**{k: v for k, v in c.items() if k in evalbench.Case.__dataclass_fields__}) for c in body.get("cases", [])][:500]
    dec = {}
    for c in cases:
        dec[c.query] = await hub.decide(base, c.query, incognito=True)
    rep = evalbench.run_bench(cases, lambda q: dec[q], partition=body.get("partition", "test"))
    rep["overlap_groups"] = evalbench.partitions_disjoint(cases)
    rep["gate"] = evalbench.gate(rep) if "curated" in rep["by_source"] else []
    return JSONResponse(rep)


@router.post("/feedback")
async def feedback(request: Request) -> JSONResponse:
    body = await request.json()
    cid, verdict = str(body.get("id") or ""), str(body.get("verdict") or "")
    if verdict not in ("useful", "harmful", "neutral") or not cid:
        return JSONResponse({"error": "id y veredicto (useful|harmful|neutral) obligatorios"}, status_code=400)
    hub = _hub(request)
    hub.feedback.record(cid, verdict, reason=str(body.get("reason") or "")[:200])
    hub.save_feedback()
    return JSONResponse({"id": cid, "state": hub.feedback.state(cid)})


# ── 15-dic: propuestas de instalación (plugin apagado, conector MCP del catálogo, skill solo «/nombre») ─────────────────────────
# Solo PROPONE y recuerda la respuesta (ids, nunca el mensaje). Instalar/activar lo hace la interfaz con las rutas de siempre,
# cuando la persona pulsa: POST /api/plugins/{id} {"enabled": true} · /api/mcp/catalog/review + /install (desactivado) · «/nombre».
def _sug_dirs(request: Request):
    from app.routes import plugins as _rp
    return _rp.data_dir(request), _rp.plugins_dir(request)


def _mcp_connected(request: Request) -> set[str]:
    mgr = getattr(request.app.state, "mcp_manager", None)
    try:
        return {str(t.server_id).lower() for t in (mgr.tools if mgr is not None else [])}
    except Exception:                                          # noqa: BLE001
        return set()


@router.post("/install-suggest")
async def install_suggest(request: Request) -> JSONResponse:
    """Body: {text, conv?, incognito?}. Devuelve {"suggestion": {...} | null}. No instala ni descarga nada."""
    import asyncio

    from app.capabilities import install_suggest as isg
    body = await request.json()
    text = body.get("text")
    if not isinstance(text, str):
        return JSONResponse({"error": "falta «text»"}, status_code=400)
    data, pdir = _sug_dirs(request)
    s = await asyncio.to_thread(isg.suggest_for_turn, query=text[:4000], conv=str(body.get("conv") or "chat")[:120], data_dir=data, plugins_dir=pdir,
                                registry=getattr(request.app.state, "skill_registry", None), incognito=bool(body.get("incognito")),
                                mcp_connected=_mcp_connected(request))
    return JSONResponse({"suggestion": s.as_dict() if s else None})


@router.post("/install-suggest/answer")
async def install_suggest_answer(request: Request) -> JSONResponse:
    """Body: {id, choice: accept|later|never, conv?, incognito?}. «never» guarda solo el id (nunca en incógnito)."""
    from app.capabilities import install_suggest as isg
    body = await request.json()
    data, _ = _sug_dirs(request)
    try:
        isg.SuggestStore(None if body.get("incognito") else data).answer(str(body.get("conv") or "chat")[:120], str(body.get("id") or ""),
                                                                     str(body.get("choice") or ""))
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    return JSONResponse({"ok": True})


@router.get("/install-suggest/settings")
async def install_suggest_settings(request: Request) -> JSONResponse:
    from app.capabilities import install_suggest as isg
    return JSONResponse(isg.SuggestStore(_sug_dirs(request)[0]).settings())


@router.post("/install-suggest/settings")
async def install_suggest_settings_set(request: Request) -> JSONResponse:
    """Body: {off?: bool, forget?: id | "*"}: apagar/encender las propuestas o volver a permitir las descartadas."""
    from app.capabilities import install_suggest as isg
    body = await request.json()
    st = isg.SuggestStore(_sug_dirs(request)[0])
    if "off" in body:
        st.set_off(bool(body["off"]))
    if body.get("forget"):
        st.forget_never(None if body["forget"] == "*" else str(body["forget"]))
    return JSONResponse(st.settings())
