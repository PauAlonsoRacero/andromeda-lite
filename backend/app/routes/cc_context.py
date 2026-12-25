"""cc_context.py — rutas de C3 (maestro Artefactos/Entornos/Claude Code, fichas CC-04/07/08/24/25): contexto, subagentes, recetas y datos locales.

Todo local (sin red salvo el Ollama del propio usuario) y sin conceder permisos: son lecturas, vistas previas y operaciones
explícitamente confirmadas por la persona."""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from app.platform_support import paths as _paths

router = APIRouter(prefix="/api/cc", tags=["CC"])


def _data_dir() -> Path:
    return _paths.data_dir()


async def _json(request: Request) -> dict:
    """Cuerpo JSON como objeto: JSON inválido o no-objeto → 400 (antes: 500 por JSONDecodeError/AttributeError). `null`/vacío → {}."""
    try:
        b = await request.json()
    except ValueError as exc:
        raise HTTPException(400, "el cuerpo debe ser JSON") from exc
    if b is None:
        return {}
    if not isinstance(b, dict):
        raise HTTPException(400, "cuerpo no válido")
    return b


def _chat_for(request: Request, body: dict):
    """Fábrica del modelo para resumir (los tests la sustituyen por un proveedor falso). None → resumen extractivo, sin modelo."""
    model = str(body.get("model") or "")
    if not model:
        return None
    from app.agent.ollama_chat import make_chat
    base = request.app.state.settings.ollama_base_url
    cand = body.get("ollama_url")
    if cand:
        # AUD: el destino de red no lo elige el cliente salvo que sea local (evita SSRF / envío del texto a un host ajeno).
        from app.agent.hooks import endpoint_is_local
        if isinstance(cand, str) and endpoint_is_local(cand):
            base = cand
    return make_chat(base, model, options={"temperature": 0, "num_ctx": 4096}, timeout=120.0)


# ── CC-04: resumir desde/hasta aquí ─────────────────────────────────────────
@router.post("/context/summarize-range")
async def summarize_range(request: Request) -> JSONResponse:
    """Resume un tramo de la conversación (`mode`: from | upto | range), conserva el original archivado y reinyecta las reglas del
    proyecto. No toca archivos. `dry_run` devuelve solo la estimación de contexto liberado sin archivar ni llamar al modelo."""
    from app.harness import partial_summary as ps
    from app.data import local_data as ld
    body = await _json(request)
    if not isinstance(body, dict):
        raise HTTPException(400, "cuerpo no válido")
    conv = str(body.get("conv_id") or "conv")[:128]
    try:
        rules = ps.project_rules_text(body.get("project_id"), user_instructions=str(body.get("instructions") or ""))
        incognito = bool(body.get("incognito"))
        r = await ps.summarize_range(body.get("messages"), mode=str(body.get("mode") or ""), index=body.get("index"),
                                     start=body.get("start"), end=body.get("end"), chat=_chat_for(request, body),
                                     focus=str(body.get("focus") or ""), rules=rules, conv=conv,
                                     data_dir=None if incognito or not ld.settings(_data_dir())["write_transcripts"] else _data_dir())
    except ps.PartialSummaryError as exc:
        raise HTTPException(400, str(exc)) from exc
    return JSONResponse(r)


@router.get("/context/archive/{conv}")
async def archive_list(conv: str) -> JSONResponse:
    from app.harness import partial_summary as ps
    return JSONResponse({"archives": ps.list_archives(_data_dir(), conv)})


@router.get("/context/archive/{conv}/{aid}")
async def archive_get(conv: str, aid: str) -> JSONResponse:
    """Transcripción original del tramo resumido (para verla o deshacer el resumen)."""
    from app.harness import partial_summary as ps
    j = ps.read_archive(_data_dir(), conv, aid)
    if j is None:
        raise HTTPException(404, "no existe esa transcripción archivada")
    return JSONResponse(j)


# ── CC-24: penalización de caché al cambiar de modelo ───────────────────────
def _meter():
    from app.routes.agent import _meter as m
    return m()


@router.post("/model-switch/estimate")
async def switch_estimate(request: Request) -> JSONResponse:
    """Aviso previo al cambio de modelo: tokens a reprocesar y tiempo estimado con lo MEDIDO del modelo destino (nunca inventado)."""
    from app.core import cache_penalty as cpn
    body = await _json(request)
    if not isinstance(body, dict) or not str(body.get("to_model") or "").strip():
        raise HTTPException(400, "falta to_model")
    to_model, frm = str(body["to_model"])[:200], str(body.get("from_model") or "")[:200]
    tokens = body.get("prompt_tokens")
    if not isinstance(tokens, int) or isinstance(tokens, bool):
        ms = body.get("messages") if isinstance(body.get("messages"), list) else []
        m = _meter()
        tokens = sum(m.estimate(str(x.get("content", "")), model=frm or None) + 4 for x in ms if isinstance(x, dict))
    loaded = body.get("target_loaded")
    est = cpn.estimate_switch(tokens, from_model=frm, to_model=to_model, target_samples=_meter().recent(50, to_model),
                              target_loaded=loaded if isinstance(loaded, bool) else None)
    return JSONResponse(est)


@router.post("/model-switch/measure")
async def switch_measure(request: Request) -> JSONResponse:
    """Tras el primer turno con el modelo nuevo: contrasta el aviso con la penalización medida y la guarda (solo cifras)."""
    from app.core import cache_penalty as cpn
    body = await _json(request)
    est, first = (body or {}).get("estimate"), (body or {}).get("first_turn")
    if not isinstance(est, dict) or not isinstance(first, dict):
        raise HTTPException(400, "faltan estimate y first_turn")
    if body.get("incognito"):
        return JSONResponse({"measured": cpn.measure(first), "compare": cpn.compare(est, cpn.measure(first))})
    return JSONResponse(cpn.record(_data_dir(), est, cpn.measure(first)))


@router.get("/model-switch/history")
async def switch_history() -> JSONResponse:
    from app.core import cache_penalty as cpn
    return JSONResponse({"history": cpn.history(_data_dir())})


# ── CC-06: recetas de ejecución y verificación por proyecto ─────────────────
def _folder_root(folder_id: str) -> Path:
    from app.routes.code import _root
    return _root(folder_id)


@router.get("/recipes")
async def recipes_list(folder_id: str) -> JSONResponse:
    from app.control_plane import code_recipes as recipes
    return JSONResponse(recipes.listing(_folder_root(folder_id), _data_dir()))


@router.post("/recipes/approve")
async def recipes_approve(request: Request) -> JSONResponse:
    """Aprobación EXPLÍCITA de la persona de lo que vio (`fingerprint`). No concede permisos de ejecución."""
    from app.control_plane import code_recipes as recipes
    b = await _json(request)
    try:
        return JSONResponse(recipes.approve(_folder_root(str((b or {}).get("folder_id") or "")), _data_dir(), str((b or {}).get("name") or ""),
                                            str((b or {}).get("fingerprint") or "")))
    except recipes.RecipeError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/recipes/revoke")
async def recipes_revoke(request: Request) -> JSONResponse:
    from app.control_plane import code_recipes as recipes
    b = await _json(request)
    return JSONResponse({"revoked": recipes.revoke(_folder_root(str((b or {}).get("folder_id") or "")), _data_dir(), str((b or {}).get("name") or ""))})


@router.post("/recipes/run-plan")
async def recipes_run_plan(request: Request) -> JSONResponse:
    """`/run` y `/verify`: devuelve el texto a enviar al agente si la receta está aprobada y sin cambios; si no, 409."""
    from app.control_plane import code_recipes as recipes
    b = await _json(request)
    try:
        return JSONResponse(recipes.run_plan(_folder_root(str((b or {}).get("folder_id") or "")), _data_dir(), str((b or {}).get("name") or "")))
    except recipes.RecipeError as exc:
        raise HTTPException(409, str(exc)) from exc


# ── CC-08: auditoría de instrucciones y coste de extensiones ────────────────
def _trust():
    from app.routes.agent import _trust as t
    return t()


@router.get("/instruction-audit")
async def instruction_audit(request: Request, folder_id: str) -> JSONResponse:
    """Solo lectura: recorte exacto, contradicciones, rutas inexistentes, duplicados y coste en contexto de skills y herramientas MCP."""
    from app.harness import instruction_audit as ia
    root = _folder_root(folder_id)
    rep = ia.audit_instructions(root, trust=_trust(), user_dir=_data_dir())
    st = request.app.state
    skills, usage = [], None
    reg = getattr(st, "skill_registry", None)
    if reg is not None:
        from app.skills.curation import index_line
        skills = [{"id": s.id, "line": index_line(s)} for s in reg.skills.values()]
        try:
            from app.skills.usage import UsageStore
            usage = {k: v for k, v in UsageStore(_data_dir()).view()["skills"].items()}
        except Exception:                                                # noqa: BLE001 — sin datos de uso no se afirma «sin uso»
            usage = None
    mgr = getattr(st, "mcp_manager", None)
    tools = [{"server": getattr(t, "server_id", "?"), "name": t.name, "description": t.description, "schema": t.input_schema}
             for t in (getattr(mgr, "tools", None) or [])]
    return JSONResponse({"instructions": rep, "extensions": ia.extension_costs(skills, tools, skill_usage=usage)})


@router.post("/instruction-audit/apply")
async def instruction_audit_apply(request: Request) -> JSONResponse:
    """Aplica UNA propuesta tal como se mostró (misma huella). Copia previa fuera del repositorio."""
    from app.harness import instruction_audit as ia
    b = await _json(request)
    try:
        return JSONResponse(ia.apply_proposal(_folder_root(str((b or {}).get("folder_id") or "")), _data_dir(), str((b or {}).get("id") or ""),
                                              str((b or {}).get("confirm") or ""), trust=_trust(), user_dir=_data_dir()))
    except ia.AuditError as exc:
        raise HTTPException(409, str(exc)) from exc


# ── CC-07: vista previa de «Al compactar, conserva…» ────────────────────────
@router.post("/context/compaction-notes")
async def compaction_notes(request: Request) -> JSONResponse:
    from app.context import compact_notes as cn
    b = await _json(request)
    texts = [str(x)[:20000] for x in ((b or {}).get("texts") or [])[:20]]
    notas, dropped = cn.extract_notes(texts)
    return JSONResponse({"notes": notas, "dropped": dropped, "max_notes": cn.MAX_NOTES, "note_chars": cn.NOTE_CHARS, "total_chars": cn.TOTAL_CHARS})


# ── CC-05: subagentes definidos como archivos ───────────────────────────────
@router.get("/subagents")
async def subagents_list(folder_id: str | None = None) -> JSONResponse:
    from app.harness import subagent_files as sf
    from app.harness import subagents as sa
    root = _folder_root(folder_id) if folder_id else None
    r = sf.discover(root, _data_dir(), trusted=bool(root and _trust().is_trusted(root)), builtin=sa.load())
    return JSONResponse({"builtin": [sf.describe(s) for s in sa.load().values()], "profiles": [sf.describe(s) for s in r["profiles"].values()], "errors": r["errors"], "skipped_untrusted": r["skipped_untrusted"]})


# ── CC-25: inventario y purga de datos locales por proyecto ─────────────────
async def _ld_args(request: Request) -> tuple[Path, list[str], list[str] | None, dict]:
    b = await _json(request)
    b = b if isinstance(b, dict) else {}
    convs = [str(c) for c in (b.get("convs") or []) if isinstance(c, str)][:200]
    kinds = b.get("kinds") if isinstance(b.get("kinds"), list) else None
    return _folder_root(str(b.get("folder_id") or "")), convs, kinds, b


@router.post("/local-data/plan")
async def local_data_plan(request: Request) -> JSONResponse:
    """Vista previa (solo lectura): qué hay en disco de esta carpeta, cuánto ocupa y por qué existe."""
    from app.data import local_data as ld
    root, convs, kinds, _b = await _ld_args(request)
    try:
        return JSONResponse(ld.plan(_data_dir(), root, convs, kinds))
    except ld.LocalDataError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/local-data/purge")
async def local_data_purge(request: Request) -> JSONResponse:
    """Purga lo mostrado en la vista previa (misma huella `confirm`). No toca nada fuera de esta carpeta ni de la carpeta de datos."""
    from app.data import local_data as ld
    root, convs, kinds, b = await _ld_args(request)
    try:
        out = ld.purge(_data_dir(), root, convs, str(b.get("confirm") or ""), kinds)
        if "turn_log" in out["purged"]:                       # lo apuntado de cada acción se va con los pasos guardados
            from app.agent import effect_journal
            for c in convs or []:
                effect_journal.purge(_data_dir(), str(c))
        return JSONResponse(out)
    except ld.LocalDataError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/local-data/settings")
async def local_data_settings() -> JSONResponse:
    from app.data import local_data as ld
    return JSONResponse(ld.settings(_data_dir()))


@router.put("/local-data/settings")
async def local_data_settings_put(request: Request) -> JSONResponse:
    from app.data import local_data as ld
    b = await _json(request)
    if not isinstance(b, dict) or not isinstance(b.get("write_transcripts"), bool):
        raise HTTPException(400, "write_transcripts debe ser booleano")
    return JSONResponse(ld.set_write_transcripts(_data_dir(), b["write_transcripts"]))
