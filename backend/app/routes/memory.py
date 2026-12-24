"""
memory.py — API de memoria semántica de Andromeda.

GET  /api/memory/stats         → estadísticas del memory store
GET  /api/memory/search?q=...  → buscar memorias relevantes
POST /api/memory               → guardar una memoria manualmente
DELETE /api/memory/{id}        → eliminar una memoria
DELETE /api/memory             → limpiar toda la memoria
"""

from app.platform_support import paths as _paths
import asyncio
import logging

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

logger = logging.getLogger("andromeda.routes.memory")
router = APIRouter()


def _get_memory(request: Request):
    return getattr(request.app.state, 'memory_store', None)


def _get_profile(request: Request):
    return getattr(request.app.state, 'memory_profile', None)


# ── Perfil de memoria unificado (estilo Claude: un solo bloque) ──────────────

@router.get("/profile")
async def get_profile(request: Request) -> JSONResponse:
    prof = _get_profile(request)
    if not prof:
        return JSONResponse(content={"text": "", "facts": {}, "manual": "", "is_empty": True})
    return JSONResponse(content=prof.get())


@router.put("/profile")
async def set_profile(request: Request) -> JSONResponse:
    """El usuario edita el bloque entero a mano. Body: {"text": "..."}"""
    prof = _get_profile(request)
    if not prof:
        return JSONResponse(status_code=503, content={"error_key": "err.profile_unavailable"})
    body = await request.json()
    prof.set_manual(body.get("text", ""))
    return JSONResponse(content=prof.get())


@router.delete("/profile/fact/{topic}")
async def delete_profile_fact(topic: str, request: Request) -> JSONResponse:
    prof = _get_profile(request)
    if not prof:
        return JSONResponse(status_code=503, content={"error_key": "err.profile_unavailable"})
    ok = prof.delete_fact(topic)
    return JSONResponse(content={"success": ok, **prof.get()})


@router.delete("/profile")
async def clear_profile(request: Request) -> JSONResponse:
    prof = _get_profile(request)
    if prof:
        prof.clear()
    return JSONResponse(content={"success": True})


@router.get("/stats")
async def memory_stats(request: Request) -> JSONResponse:
    mem = _get_memory(request)
    if not mem:
        return JSONResponse(content={"enabled": False, "total": 0})
    stats = mem.get_stats()
    stats["enabled"] = True
    return JSONResponse(content=stats)


@router.get("/search")
async def search_memory(q: str, k: int = 5, exclude_sensitive: bool = False, scope: str | None = None,
                        request: Request = None) -> JSONResponse:
    """Busca y dice el estado de la consulta (NEW-22): found / no_match / skipped / unavailable / partial."""
    from app.memory.recall import RecallResult, query_ref
    mem = _get_memory(request)
    if scope is not None and not (scope == "global" or scope.startswith(("project:", "only:project:"))):
        return JSONResponse(status_code=422, content={"error_key": "err.bad_scope", "detail": "scope"})
    if not mem:
        rr = RecallResult("unavailable", [], "store_missing", scope or "global", query_ref(q), False, False)
        return JSONResponse(content={**rr.as_dict(), "enabled": False})
    from app.memory.recall import recall_status
    try:
        rr = await recall_status(mem, q, k=k, scope=None if scope == "global" else scope)
    except Exception:                                    # noqa: BLE001 — un fallo de la consulta no es «sin resultados»
        rr = RecallResult("unavailable", [], "query_failed", scope or "global", query_ref(q), False, True)
    results = list(rr.items)
    if exclude_sensitive:                      # clientes externos (servidor MCP): nada de temas sensibles sin consentimiento
        from app.memory.structure import es_sensible
        results = [r for r in results if not es_sensible(str(r.get("content", "")))]
    return JSONResponse(content={**rr.meta(), "results": results, "count": len(results), "explain": rr.explain()})


@router.get("/list")
async def list_memories(request: Request, exclude_sensitive: bool = False) -> JSONResponse:
    mem = _get_memory(request)
    if not mem:
        return JSONResponse(status_code=503, content={"error_key": "err.memory_unavailable"})
    items = await mem.list_all()
    if exclude_sensitive:
        from app.memory.structure import es_sensible
        items = [r for r in items if not es_sensible(str(r.get("content", "")))]
    return JSONResponse(content={"memories": items, "count": len(items)})


@router.post("")
async def save_memory(request: Request) -> JSONResponse:
    mem = _get_memory(request)
    if not mem:
        return JSONResponse(status_code=503, content={"error_key": "err.memory_unavailable"})
    body     = await request.json()
    if not isinstance(body, dict):
        return JSONResponse(status_code=400, content={"error_key": "err.invalid_input"})
    content  = body.get("content", "")
    source   = body.get("source", "manual")
    category = body.get("category", "general")
    if not isinstance(content, str) or not isinstance(source, str) or not isinstance(category, str):
        return JSONResponse(status_code=400, content={"error_key": "err.invalid_input"})     # antes: 500 interno
    if not content.strip():
        return JSONResponse(status_code=400, content={"error_key": "err.content_required"})
    if len(content) > 20_000:                                   # un recuerdo es un dato breve; evita volcar un documento entero
        return JSONResponse(status_code=413, content={"error_key": "err.too_large"})
    mem_id = await mem.save(content=content, source=source, category=category, importance=0.8)
    return JSONResponse(content={"success": True, "id": mem_id})


# Las rutas fijas deben ir antes o con otro prefijo: esta captura cualquier
# segmento ("/fact" se interpretaba como un id y no se borraba nada).
@router.delete("/{memory_id}")
async def delete_memory(memory_id: str, request: Request) -> JSONResponse:
    mem = _get_memory(request)
    if not mem:
        return JSONResponse(status_code=503, content={"error_key": "err.memory_unavailable"})
    try:                                                       # P41: borrar un recuerdo INFERIDO = falso recuerdo
        r = mem._db().execute("SELECT origin FROM memories WHERE id=?", (memory_id,)).fetchone()
        if r and (r[0] or "").lower() in ("ai", "inferred", "inferido"):
            from app.observability import agent_metrics as _am
            _am.inc("memory_false_recall")
    except Exception:                                          # noqa: BLE001
        pass
    await mem.delete(memory_id)
    return JSONResponse(content={"success": True})


@router.delete("")
async def clear_memory(request: Request) -> JSONResponse:
    mem = _get_memory(request)
    if not mem:
        return JSONResponse(status_code=503, content={"error_key": "err.memory_unavailable"})
    count = await mem.clear()
    return JSONResponse(content={"success": True, "deleted": count})


@router.get("/semantic")
async def semantic_status() -> JSONResponse:
    """Estado de la memoria por significado (modelo, descarga, recuerdos completados)."""
    from app.memory.semantic_setup import STATE
    return JSONResponse(dict(STATE))


@router.post("/semantic/download")
async def semantic_download(request: Request) -> JSONResponse:
    """SEC-11: descarga el modelo de embeddings SOLO con consentimiento explícito (`{"confirm": true}`).
    Respeta «Sin red»: con la red apagada responde 409 y no conecta a nada."""
    try:
        body = await request.json()
    except Exception:                                          # noqa: BLE001
        body = {}
    if not isinstance(body, dict) or body.get("confirm") is not True:
        return JSONResponse(status_code=400, content={"error_key": "err.confirm_required"})
    from app.platform_support.flags import get_flag
    from app.security.netpolicy import policy
    settings = request.app.state.settings
    if policy.offline() or not get_flag(settings, "andromeda_network_egress"):
        return JSONResponse(status_code=409, content={"error_key": "err.offline_mode"})
    from app.core.background import spawn
    from app.memory.semantic_setup import STATE, ensure_semantic_memory
    STATE.update(status="queued", error="")
    spawn(ensure_semantic_memory(settings, getattr(request.app.state, "memory_store", None), intentos=3,
                                 espera_s=5.0, consentido=True), name="semantic-download")
    return JSONResponse({"success": True, "status": "queued"})


# ── Memoria estilo Claude: secciones, archivos, edición e importación ──────

@router.get("/files")
async def memory_files(request: Request) -> JSONResponse:
    """Memoria agrupada: Tú, Temas, Áreas, Personas y Notas."""
    from app.memory.structure import build
    return JSONResponse(build(getattr(request.app.state, "memory_profile", None)))


@router.get("/core")
async def get_core(request: Request) -> JSONResponse:
    prof = _get_profile(request)
    if not prof:
        return JSONResponse({"keys": [], "max": 8, "max_chars": 800})
    return JSONResponse({"keys": prof.get_core(), "max": prof.MAX_CORE, "max_chars": prof.MAX_CORE_CHARS})


@router.put("/core")
async def set_core(request: Request) -> JSONResponse:
    """Fija datos en el núcleo (siempre en contexto del agente). Body: {"keys": ["clave", ...]}. [] lo vacía."""
    prof = _get_profile(request)
    if not prof:
        return JSONResponse(status_code=503, content={"error_key": "err.profile_unavailable"})
    body = await request.json()
    try:
        return JSONResponse({"keys": prof.set_core(body.get("keys", []))})
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})


@router.put("/profile/fact")
async def edit_fact(request: Request) -> JSONResponse:
    body = await request.json()
    perfil = request.app.state.memory_profile
    clave, texto = str(body.get("key") or ""), str(body.get("text") or "").strip()
    if not clave or not texto:
        return JSONResponse(status_code=400, content={"error_key": "err.invalid_request"})
    perfil.upsert_fact(clave, texto[:500])
    return JSONResponse({"ok": True})


@router.delete("/profile/fact")
async def delete_fact(request: Request, key: str) -> JSONResponse:
    perfil = request.app.state.memory_profile
    texto = (perfil.get().get("facts", {}) or {}).get(key)
    borrado = perfil.delete_fact(key)
    await _sync_store(request, [texto] if texto else [])
    return JSONResponse({"deleted": borrado})


@router.delete("/profile/file")
async def delete_file(request: Request, section: str, file: str) -> JSONResponse:
    """Borra todos los datos de un "archivo" (p. ej. Temas → Gustos)."""
    from app.memory.structure import seccion_de
    perfil = request.app.state.memory_profile
    borrados, textos = 0, []
    for clave, texto in list(perfil.get().get("facts", {}).items()):
        if seccion_de(clave) == (section, file) and perfil.delete_fact(clave):
            borrados += 1
            textos.append(texto)
    await _sync_store(request, textos)
    return JSONResponse({"deleted": borrados})


@router.post("/purge-sensitive")
async def purge_sensitive(request: Request) -> JSONResponse:
    """Al apagar "Incluir temas sensibles": se eliminan los ya guardados, del perfil
    y de la memoria por significado. Con {"dry_run": true} sólo lista qué se borraría (F34: marcar y preguntar)."""
    from app.memory.structure import es_sensible
    perfil = request.app.state.memory_profile
    store = getattr(request.app.state, "memory_store", None)
    try:
        dry = bool((await request.json()).get("dry_run"))
    except Exception:                                     # noqa: BLE001
        dry = False
    if dry:
        cand = [t for t in (perfil.get().get("facts", {}) or {}).values() if es_sensible(t)]
        if store is not None:
            cand += [r["content"] for r in await store.list_all(limit=5000) if es_sensible(r.get("content", ""))]
        return JSONResponse({"dry_run": True, "candidates": sorted(set(cand))})
    borrados = 0
    for clave, texto in list(perfil.get().get("facts", {}).items()):
        if es_sensible(texto) and perfil.delete_fact(clave):
            borrados += 1
    fallidos = 0
    if store is not None:
        for rec in await store.list_all(limit=5000):
            if es_sensible(rec.get("content", "")):
                if await store.delete(rec["id"]):
                    borrados += 1
                else:
                    fallidos += 1
    return JSONResponse({"deleted": borrados, "failed": fallidos})


@router.get("/log")
async def memory_log(request: Request, limit: int = 50) -> JSONResponse:
    """Qué se añadió, sustituyó o borró (y quién lo hizo), para revisarlo y deshacerlo."""
    store = _get_memory(request)
    if not store:
        return JSONResponse(status_code=503, content={"error_key": "err.memory_unavailable"})
    return JSONResponse({"log": store.history(min(max(limit, 1), 200))})


@router.post("/log/{log_id}/undo")
async def memory_undo(request: Request, log_id: int) -> JSONResponse:
    store = _get_memory(request)
    if not store:
        return JSONResponse(status_code=503, content={"error_key": "err.memory_unavailable"})
    ok = await asyncio.to_thread(store.undo, log_id)
    return JSONResponse(status_code=200 if ok else 404, content={"undone": ok})


@router.get("/export")
async def memory_export(request: Request, fmt: str = "json") -> Response:
    """Exporta toda la memoria (portabilidad): JSON o Markdown."""
    store = _get_memory(request)
    if not store:
        return JSONResponse(status_code=503, content={"error_key": "err.memory_unavailable"})
    if fmt not in ("json", "md"):
        return JSONResponse(status_code=400, content={"error_key": "err.invalid_request"})
    texto = await store.export(fmt)
    return Response(content=texto, media_type="application/json" if fmt == "json" else "text/markdown",
                    headers={"Content-Disposition": f'attachment; filename="memoria-andromeda.{fmt}"'})


# ── Fase 2.1/2.2: memoria congelada, panel «usado en esta sesión», pendientes y exportación editable ─────────────
def _data_dir():
    import os
    from pathlib import Path
    return _paths.data_dir()


@router.get("/injected")
async def memory_injected(request: Request, conv: str) -> JSONResponse:
    """Lo que entra EXACTAMENTE en el contexto de esa conversación (memoria congelada al abrirla) y lo que se excluyó."""
    from app.memory.frozen import frozen_memory
    if len(conv) > 128:
        return JSONResponse(status_code=422, content={"error_key": "err.invalid_request"})
    return JSONResponse(frozen_memory().injected(conv, _get_profile(request)))


@router.post("/injected/exclude")
async def memory_exclude(request: Request) -> JSONResponse:
    """«No usar en este chat»: `item` = core:<clave> | file:<sección/archivo>; `on=false` lo vuelve a incluir."""
    from app.memory.frozen import frozen_memory
    b = await request.json()
    conv, item = str(b.get("conv") or ""), str(b.get("item") or "")
    if not conv or len(conv) > 128 or not (item.startswith("core:") or item.startswith("file:")) or len(item) > 200:
        return JSONResponse(status_code=422, content={"error_key": "err.invalid_request"})
    frozen_memory().exclude(conv, item, bool(b.get("on", True)))
    return JSONResponse({"excluded": frozen_memory().excluded(conv)})


@router.get("/pending")
async def memory_pending() -> JSONResponse:
    from app.memory.pending import PendingStore
    return JSONResponse({"items": PendingStore(_data_dir()).list()})


@router.post("/pending/{item_id}/approve")
async def memory_pending_approve(item_id: str, request: Request) -> JSONResponse:
    from app.memory import index as mindex
    from app.memory.pending import PendingStore
    it = PendingStore(_data_dir()).take(item_id)
    if it is None:
        return JSONResponse(status_code=404, content={"error_key": "err.not_found"})
    try:
        clave = mindex.write_line(_get_profile(request), it["path"], it["text"], origin=it.get("origin") or "ai")
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})
    return JSONResponse({"approved": True, "key": clave})


@router.delete("/pending/{item_id}")
async def memory_pending_reject(item_id: str) -> JSONResponse:
    from app.memory.pending import PendingStore
    return JSONResponse({"rejected": PendingStore(_data_dir()).take(item_id) is not None})


@router.get("/export-md")
async def memory_export_md(request: Request) -> Response:
    from app.memory.portable import export_md
    return Response(content=export_md(_get_profile(request)), media_type="text/markdown; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="memoria-andromeda.md"'})


@router.post("/import-md/preview")
async def memory_import_preview(request: Request) -> JSONResponse:
    """Valida el Markdown y devuelve las diferencias con la memoria actual. NO escribe nada."""
    from app.memory.portable import PortableError, diff, parse
    b = await request.json()
    try:
        entries = parse(str(b.get("text") or ""))
    except PortableError as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})
    return JSONResponse({"entries": diff(_get_profile(request), entries)})


@router.post("/import-md/apply")
async def memory_import_apply(request: Request) -> JSONResponse:
    """Escribe SOLO las entradas aprobadas (`ids`), con origen «importada»."""
    from app.platform_support.flags import get_flag
    from app.memory.portable import PortableError, apply, parse
    b = await request.json()
    try:
        entries = parse(str(b.get("text") or ""))
    except PortableError as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})
    ids = b.get("ids")
    if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
        return JSONResponse(status_code=422, content={"error_key": "err.invalid_request"})
    st = getattr(request.app.state, "settings", None)
    allow = bool(get_flag(st, "andromeda_mem_sensitive")) if st else True
    return JSONResponse(apply(_get_profile(request), entries, set(ids), allow))


@router.get("/import-prompt")
async def import_prompt() -> JSONResponse:
    """Prompt para pedir a otro asistente lo que recuerda del usuario."""
    import os
    from app.memory.structure import IMPORT_PROMPT
    lang = (os.environ.get("ANDROMEDA_LANGUAGE") or "es")[:2]
    return JSONResponse({"prompt": IMPORT_PROMPT.get(lang, IMPORT_PROMPT["en"])})


@router.post("/import")
async def import_memory(request: Request) -> JSONResponse:
    """Importa lo que otro asistente recuerda: cada línea se clasifica con el
    extractor (nombre, gustos, proyectos…) y lo que no encaja queda como nota."""
    from app.memory.extractor import extract_memories, topic_key
    from app.memory.structure import parse_import
    body = await request.json()
    perfil = request.app.state.memory_profile
    store = getattr(request.app.state, "memory_store", None)
    guardados = 0
    texto = body.get("text") or ""
    if not isinstance(texto, str):
        return JSONResponse(status_code=400, content={"error_key": "err.invalid_input"})
    for linea in parse_import(texto):
        hallados = extract_memories(linea)
        if hallados:
            for contenido, categoria, tema in hallados:
                perfil.upsert_fact(topic_key(tema, contenido), contenido)
        else:
            perfil.upsert_fact(topic_key("explicit:importado", linea), linea)
        if store is not None:
            try:
                await store.save(linea, source="import", category="fact")
            except Exception:                             # noqa: BLE001
                pass
        guardados += 1
    return JSONResponse({"imported": guardados})



@router.post("/profile/file/rewrite")
async def rewrite_file(request: Request) -> JSONResponse:
    """Guarda el contenido de un tema editado a mano (una línea por dato)."""
    from app.memory.structure import replace_file
    body = await request.json()
    lineas = [l.lstrip("-*• ").strip() for l in str(body.get("text") or "").splitlines()]
    from app.memory.structure import file_lines
    antes = file_lines(request.app.state.memory_profile, str(body.get("section")), str(body.get("file")))
    # VIS-06: control de conflictos. Si el editor manda las líneas con las que empezó (`base`) y el tema ha cambiado
    # mientras tanto (otra ventana, la IA, la memoria automática), no se pisa: 409 con lo actual para comparar. `force`
    # sobrescribe a sabiendas. Sin `base` se comporta como antes.
    base = body.get("base")
    if isinstance(base, list) and not body.get("force") and [str(x) for x in base] != list(antes):
        return JSONResponse(status_code=409, content={"error": True, "code": "CONFLICT", "error_key": "save.conflict",
                                                      "current": list(antes)})
    n = replace_file(request.app.state.memory_profile, str(body.get("section")),
                     str(body.get("file")), [l for l in lineas if l])
    await _sync_store(request, [a for a in antes if a not in lineas])
    return JSONResponse({"facts": n})


@router.post("/profile/file/ai-edit")
async def ai_edit_file(request: Request) -> JSONResponse:
    """Como en Claude: se describe el cambio y la IA local reescribe el tema."""
    import httpx
    from app.memory.structure import edit_prompt, file_lines, parse_edit, replace_file
    from app.ollama_resolver import resolve_ollama_url
    body = await request.json()
    seccion, archivo = str(body.get("section")), str(body.get("file"))
    instruccion = str(body.get("instruction") or "").strip()[:1000]
    if not instruccion:
        return JSONResponse(status_code=400, content={"error_key": "err.invalid_request"})
    perfil = request.app.state.memory_profile
    registro = request.app.state.registry
    candidatos = registro.get_eligible_for_tier(4) or registro.fallback_specialists(4)
    modelo = candidatos[0].model_name if candidatos else None
    url = await resolve_ollama_url(request.app.state.settings.ollama_base_url)
    if not modelo or not url:
        return JSONResponse(status_code=503, content={"error_key": "err.ollama_offline"})
    actuales = file_lines(perfil, seccion, archivo)
    try:
        await __import__("app.providers.single_model", fromlist=["ensure_logged"]).ensure_logged(url, modelo, donde="memoria · edición con IA")   # un solo LLM
        async with httpx.AsyncClient(trust_env=False) as c:
            r = await c.post(f"{url}/api/chat", json={
                "model": modelo, "stream": False, "keep_alive": "30m",
                "options": {"temperature": 0.2},
                "messages": [{"role": "user", "content": edit_prompt(
                    str(body.get("name") or archivo), actuales, instruccion)}],
            }, timeout=120.0)
        r.raise_for_status()
        nuevas = parse_edit((r.json().get("message") or {}).get("content", ""))
    except Exception as exc:                              # noqa: BLE001
        logger.warning(f"Edición de memoria con IA falló: {exc}")
        return JSONResponse(status_code=502, content={"error_key": "err.memory_ai_edit"})
    replace_file(perfil, seccion, archivo, nuevas)
    await _sync_store(request, [a for a in actuales if a not in nuevas])
    return JSONResponse({"lines": nuevas, "before": actuales})



async def _sync_store(request: Request, textos: list[str]) -> None:
    """Lo que se borra o reescribe en el perfil se borra también del almacén
    semántico. Antes solo desaparecía de la pantalla y se seguía recuperando."""
    store = getattr(request.app.state, "memory_store", None)
    if store is not None and textos:
        try:
            await store.delete_texts(textos)
        except Exception as exc:                          # noqa: BLE001
            logger.debug(f"Sincronización con el almacén falló: {exc}")


# ── P15: bloques tipados, índice y consolidación ─────────────────────────────
@router.get("/blocks")
async def memory_blocks(request: Request, scope: str | None = None, history: bool = False) -> JSONResponse:
    """Bloques con tipo, origen, confianza, uso y «por qué se recuerda» (§11.8), más el coste en tokens del índice."""
    from app.memory import blocks as mb
    store = _get_memory(request)
    if not store:
        return JSONResponse(status_code=503, content={"error_key": "err.memory_unavailable"})
    bl = await asyncio.to_thread(mb.list_blocks, store, scope=scope, include_history=history)
    idx, tok = await asyncio.to_thread(mb.index_md, store, scope=scope)
    return JSONResponse({"blocks": [b.as_dict() for b in bl], "index": idx, "index_tokens": tok,
                         "index_max_tokens": mb.INDEX_MAX_TOKENS})


@router.put("/blocks/{block_id}")
async def memory_block_update(request: Request, block_id: str) -> JSONResponse:
    from app.memory import blocks as mb
    store = _get_memory(request)
    if not store:
        return JSONResponse(status_code=503, content={"error_key": "err.memory_unavailable"})
    b = await request.json()
    try:
        r = await asyncio.to_thread(mb.update_block, store, block_id, value=b.get("value"), label=b.get("label"),
                                    kind=b.get("kind"), critical=b.get("critical"), by="user")
    except KeyError:
        return JSONResponse(status_code=404, content={"error_key": "err.not_found"})
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})
    return JSONResponse(r)


@router.post("/blocks/{block_id}/confirm")
async def memory_block_confirm(request: Request, block_id: str) -> JSONResponse:
    """Promueve un dato de origen externo a permanente: solo por acción explícita del usuario (ASI06, §11.8)."""
    from app.memory import blocks as mb
    store = _get_memory(request)
    if not store:
        return JSONResponse(status_code=503, content={"error_key": "err.memory_unavailable"})
    ok = await asyncio.to_thread(mb.confirm_block, store, block_id)
    return JSONResponse(status_code=200 if ok else 404, content={"confirmed": ok})


@router.post("/consolidate")
async def memory_consolidate(request: Request) -> JSONResponse:
    """Consolidación manual (sin modelo: reglas; con «extracción con modelo» activada y modelo pequeño instalado: también contradicciones)."""
    from app.memory import blocks as mb
    from app.memory.consolidation_job import _modelo_pequeno
    store = _get_memory(request)
    if not store:
        return JSONResponse(status_code=503, content={"error_key": "err.memory_unavailable"})
    res = await mb.consolidate(store, model=await _modelo_pequeno(request.app), by="user")
    return JSONResponse({**res, **mb.stats(store)})


# ── NEW-19/24: rechazar hipótesis y categorías de personalización ─────────────
@router.post("/blocks/{block_id}/reject")
async def memory_block_reject(request: Request, block_id: str) -> JSONResponse:
    """El usuario rechaza un dato (p. ej. una inferencia equivocada): sale del índice y de la búsqueda y no vuelve a
    deducirse. Reversible desde el registro. Rechazar o confirmar NO cambia ningún permiso."""
    from app.memory import blocks as mb
    store = _get_memory(request)
    if not store:
        return JSONResponse(status_code=503, content={"error_key": "err.memory_unavailable"})
    ok = await asyncio.to_thread(mb.reject_block, store, block_id)
    return JSONResponse(status_code=200 if ok else 404, content={"rejected": ok})


@router.get("/personalization")
async def memory_personalization(request: Request) -> JSONResponse:
    """Categorías que Andromeda puede deducir y cuáles ha desactivado el usuario."""
    store = _get_memory(request)
    if not store:
        return JSONResponse(status_code=503, content={"error_key": "err.memory_unavailable"})
    with store._lock:
        cats = sorted({r[0] or "general" for r in store._db().execute("SELECT DISTINCT category FROM memories")} |
                      {"general", "preference", "style", "code", "devops", "database", "architecture"})
    dis = store.disabled_categories()
    return JSONResponse({"categories": [{"category": c, "enabled": c not in dis} for c in sorted(set(cats) | dis)]})


@router.put("/personalization/{category}")
async def memory_personalization_set(request: Request, category: str) -> JSONResponse:
    store = _get_memory(request)
    if not store:
        return JSONResponse(status_code=503, content={"error_key": "err.memory_unavailable"})
    b = await request.json()
    if not isinstance(b.get("enabled"), bool):
        return JSONResponse(status_code=422, content={"error": "«enabled» debe ser true o false"})
    try:
        r = await asyncio.to_thread(store.set_category_enabled, category, b["enabled"])
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})
    return JSONResponse(r)


# ── NEW-23: apoyo de un dato ───────────────────────────────────────────────────
@router.get("/blocks/{block_id}/support")
async def memory_block_support(request: Request, block_id: str) -> JSONResponse:
    """Fuentes independientes que apoyan un dato (los usos y las repeticiones no cuentan como apoyo)."""
    store = _get_memory(request)
    if not store:
        return JSONResponse(status_code=503, content={"error_key": "err.memory_unavailable"})
    try:
        return JSONResponse(await asyncio.to_thread(store.support, block_id))
    except KeyError:
        return JSONResponse(status_code=404, content={"error_key": "err.not_found"})


# ── NEW-06: memoria por fechas ──────────────────────────────────────────────
@router.get("/timeline")
async def memory_timeline(request: Request, q: str = "", as_of: str | None = None, since: str | None = None,
                          until: str | None = None, scope: str | None = None, k: int = 20,
                          basis: str = "recorded") -> JSONResponse:
    """Qué se sabía en una fecha (`as_of`) o qué cambió entre `since` y `until`, con versiones, procedencia y la fecha
    del hecho separada de la de registro (desconocida si no consta)."""
    import re as _re
    store = _get_memory(request)
    if not store:
        from app.memory.recall import RecallResult, query_ref
        return JSONResponse({**RecallResult("unavailable", [], "store_missing", scope or "global", query_ref(q), False).as_dict()})
    fecha = _re.compile(r"\d{4}-\d{2}-\d{2}([T ][0-9:.]+(Z|[+-]\d{2}:\d{2})?)?")
    for v in (as_of, since, until):
        if v and not fecha.fullmatch(v):
            return JSONResponse(status_code=422, content={"error_key": "err.bad_date", "detail": "YYYY-MM-DD | ISO-8601 UTC"})
    if scope is not None and not (scope.startswith(("project:", "only:project:"))):
        return JSONResponse(status_code=422, content={"error_key": "err.bad_scope", "detail": "scope"})
    try:
        rr = await asyncio.to_thread(store.timeline, q, as_of=as_of, since=since, until=until, scope=scope,
                                     k=max(1, min(int(k), 200)), basis=basis)
    except ValueError:
        return JSONResponse(status_code=422, content={"error_key": "err.bad_date", "detail": "YYYY-MM-DD | ISO-8601"})
    return JSONResponse(rr.as_dict())


# ── NEW-34: exportar/importar el almacén en formato portable v2 ──────────────
@router.get("/export-v2/preview")
async def memory_export_v2_preview(request: Request, scope: str | None = None, history: bool = False) -> JSONResponse:
    """Qué saldría (recuentos), ANTES de exportar nada."""
    from app.memory.portable import export_preview
    store = _get_memory(request)
    if not store:
        return JSONResponse(status_code=503, content={"error_key": "err.memory_unavailable"})
    return JSONResponse(await asyncio.to_thread(export_preview, store, scope=scope, include_history=history))


@router.get("/export-v2")
async def memory_export_v2(request: Request, scope: str | None = None, history: bool = False,
                           include_sensitive: bool = False) -> Response:
    from app.memory.portable import export_store_md
    store = _get_memory(request)
    if not store:
        return JSONResponse(status_code=503, content={"error_key": "err.memory_unavailable"})
    md = await asyncio.to_thread(export_store_md, store, scope=scope, include_history=history, include_sensitive=include_sensitive)
    return Response(content=md, media_type="text/markdown; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="memoria-andromeda-v2.md"'})


@router.post("/import-v2/preview")
async def memory_import_v2_preview(request: Request) -> JSONResponse:
    """Valida y compara (new / same / contradiction / tombstoned / historical). NO escribe nada."""
    from app.memory.portable import PortableError, diff_store, parse_any
    store = _get_memory(request)
    if not store:
        return JSONResponse(status_code=503, content={"error_key": "err.memory_unavailable"})
    b = await request.json()
    try:
        parsed = parse_any(str(b.get("text") or ""))
    except PortableError as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})
    if parsed["version"] == 1:
        return JSONResponse(status_code=400, content={"error": "formato v1 (perfil): usa /api/memory/import-md"})
    return JSONResponse({"entries": await asyncio.to_thread(diff_store, store, parsed), "tombstones": len(parsed["tombstones"])})


@router.post("/import-v2/apply")
async def memory_import_v2_apply(request: Request) -> JSONResponse:
    """Escribe SOLO las entradas aprobadas, siempre como inferidas (nunca confirmadas) y nunca lo borrado/rechazado."""
    from app.memory.portable import PortableError, apply_store, parse_any
    store = _get_memory(request)
    if not store:
        return JSONResponse(status_code=503, content={"error_key": "err.memory_unavailable"})
    b = await request.json()
    try:
        parsed = parse_any(str(b.get("text") or ""))
    except PortableError as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})
    if parsed["version"] == 1:
        return JSONResponse(status_code=400, content={"error": "formato v1 (perfil): usa /api/memory/import-md"})
    aprobadas = {str(x) for x in (b.get("approve") or []) if isinstance(x, str)}
    allow = bool(b.get("allow_sensitive", False))
    return JSONResponse(await apply_store(store, parsed, aprobadas, allow_sensitive=allow))
