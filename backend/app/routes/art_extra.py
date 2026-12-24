"""art_extra.py — rutas nuevas de artefactos (A5): sistema de diseño, plantillas, página interactiva, comprobaciones, fuentes de datos,
informe de sesión y ramas. Prefijo propio `/api/art2` (no choca con `/api/art/{aid}`). Todo contenido es no confiable."""
from __future__ import annotations

import asyncio
import hashlib
import json
import secrets

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from app.artifacts import env_llm as _envllm, utility_ops as _uops
from app.artifacts import branching, check as _check, design_system as _ds, page_kind as _pk, provenance as _prov, templates as _tpl
from app.artifacts.store import ArtifactError, Conflict, NotFound
from app.artifacts.tools import store
from app.platform_support import paths as _paths

router = APIRouter(prefix="/api/art2", tags=["Artefactos (extra)"])


def _err(exc: Exception):
    return HTTPException(404 if isinstance(exc, NotFound) else 400, str(exc))


async def _body(request: Request) -> dict:
    try:
        b = await request.json()
    except ValueError:
        return {}
    return b if isinstance(b, dict) else {}


# ── ART2-016 · sistema de diseño ──
def _dss() -> _ds.DesignSystemStore:
    return _ds.DesignSystemStore(_paths.data_dir())


@router.get("/design-system/{pid}")
async def ds_get(pid: str) -> JSONResponse:
    try:
        return JSONResponse(_dss().get(pid))
    except _ds.DesignSystemError as exc:
        raise _err(exc) from exc


@router.put("/design-system/{pid}")
async def ds_put(pid: str, request: Request) -> JSONResponse:
    b = await _body(request)
    try:
        return JSONResponse(_dss().put(pid, b.get("system"), b.get("revision")))
    except _ds.DesignSystemError as exc:
        raise HTTPException(409 if str(exc).startswith("conflicto") else 400, str(exc)) from exc


@router.post("/design-system/import-css")
async def ds_import_css(request: Request) -> JSONResponse:
    b = await _body(request)
    try:
        return JSONResponse(_ds.import_css(b.get("css")))
    except _ds.DesignSystemError as exc:
        raise _err(exc) from exc


@router.post("/design-system/{pid}/apply")
async def ds_apply(pid: str, request: Request) -> JSONResponse:
    """Aplica petición > sistema > defecto a los artefactos indicados. Devuelve por artefacto si se aplicó o por qué no."""
    b = await _body(request)
    try:
        system = _dss().get(pid)
        tokens = _ds.resolve(b.get("tokens") if isinstance(b.get("tokens"), dict) else None, system)
        _ds.validate({"tokens": tokens})
        s = store()
        out = []
        for aid in (b.get("artifacts") or [])[:20]:
            try:
                out.append(_ds.apply(s, str(aid), tokens, actor="user"))
            except (ArtifactError, ValueError, Conflict) as exc:
                out.append({"id": str(aid), "applied": False, "skipped": str(exc)[:160]})
        return JSONResponse({"tokens": tokens, "results": out})
    except _ds.DesignSystemError as exc:
        raise _err(exc) from exc


# ── ART2-017 · plantillas ──
@router.get("/templates")
async def templates_list(type: str | None = None, project_id: str | None = None) -> JSONResponse:
    """Listado de solo lectura con vista previa de texto."""
    try:
        return JSONResponse({"templates": _tpl.catalog(_paths.data_dir(), project_id, type)})
    except (_tpl.TemplateError, ValueError) as exc:
        raise _err(exc) from exc


@router.post("/templates/instantiate")
async def templates_instantiate(request: Request) -> JSONResponse:
    b = await _body(request)
    try:
        return JSONResponse(_tpl.instantiate(store(), str(b.get("type") or ""), str(b.get("template") or ""), str(b.get("title") or ""),
                                             data_dir=_paths.data_dir(), project_id=b.get("project_id")))
    except (_tpl.TemplateError, ArtifactError, ValueError) as exc:
        raise _err(exc) from exc


@router.get("/samples")
async def samples_list(type: str, lang: str = "es") -> JSONResponse:
    """Muestras con las que empezar un entorno vacío, con su contenido para pintar la miniatura."""
    from app.artifacts import samples as _samples
    return JSONResponse({"samples": await asyncio.to_thread(_samples.catalog, type, lang)})


@router.post("/{aid}/sample")
async def sample_apply(aid: str, request: Request) -> JSONResponse:
    """Pone la muestra `id` en el artefacto abierto (una revisión, se puede deshacer)."""
    from app.artifacts.gen import service
    from app.artifacts.gen.base import GenError
    b = await _body(request)
    try:
        return JSONResponse(await asyncio.to_thread(lambda: service.apply_sample(store(), store().get(aid), str(b.get("id") or ""), str(b.get("lang") or "es"), b.get("rename") is True)))
    except Conflict as exc:
        raise HTTPException(409, "el artefacto cambió mientras tanto") from exc
    except (ArtifactError, GenError, ValueError) as exc:
        raise _err(exc) from exc


@router.put("/templates/{pid}/{tid}")
async def templates_save(pid: str, tid: str, request: Request) -> JSONResponse:
    b = await _body(request)
    try:
        return JSONResponse(_tpl.save_project_template(_paths.data_dir(), pid, str(b.get("type") or ""), tid, b.get("name"), b.get("description"), b.get("content")))
    except (_tpl.TemplateError, ValueError) as exc:
        raise _err(exc) from exc


# ── ART2-023 · página interactiva ──
def _page_art(aid: str) -> dict:
    try:
        art = store().get(aid)
    except ArtifactError as exc:
        raise _err(exc) from exc
    if art["type"] != "page":
        raise HTTPException(400, "solo las páginas interactivas tienen este visor")
    return art


@router.get("/{aid}/page")
async def page_view(aid: str, request: Request, edit: bool = False) -> Response:
    """Página para un <iframe sandbox="allow-scripts"> (origen opaco). CSP por cabecera con nonce nuevo en cada respuesta.
    S-07: si el navegador declara el destino (Sec-Fetch-Dest) y no es un iframe, se rechaza: abierta en una pestaña la página
    perdería el sandbox. Sin la cabecera (clientes que no la envían, tests) se sirve como siempre.
    `edit`: con la barra de diseño abierta, los clics eligen elementos."""
    dest = request.headers.get("sec-fetch-dest")
    if dest and dest.lower() != "iframe":
        raise HTTPException(403, "la página solo se sirve dentro de un iframe")
    from app.core import preview_csp
    art = _page_art(aid)
    nonce = secrets.token_urlsafe(16)
    try:
        html = _pk.build_document(art["content"], nonce, edit=edit)
    except _pk.PageError as exc:
        raise HTTPException(400, str(exc)) from exc
    return Response(html, media_type="text/html; charset=utf-8", headers={"Content-Security-Policy": preview_csp.page_csp(nonce), "X-Content-Type-Options": "nosniff",
                                                                            "Referrer-Policy": "no-referrer", "Cache-Control": "no-store"})


@router.post("/{aid}/page/download")
async def page_download(aid: str, request: Request) -> Response:
    """Descarga MEDIADA: solo nombres declarados en `downloads`, tope de tamaño, CSV sin inyección de fórmulas y control del puente de salida."""
    art = _page_art(aid)
    b = await _body(request)
    name, text = str(b.get("name") or ""), b.get("text")
    decl = {d["name"]: d["mime"] for d in art["content"].get("downloads", [])}
    if name not in decl:
        raise HTTPException(403, "descarga no declarada por la página")
    if not isinstance(text, str) or len(text.encode("utf-8")) > _pk.MAX_DOWNLOAD_BYTES:
        raise HTTPException(413, "contenido de descarga demasiado grande")
    if decl[name] == "text/csv":
        text = "\n".join(("'" + l) if l[:1] in "=+-@" else l for l in text.split("\n"))
    data = text.encode("utf-8")
    from app.core.egress_bridge import EgressBlocked, bridge, http_error
    try:
        bridge().guard_download(name, data, project="artifacts")
    except EgressBlocked as blk:
        code, payload = http_error(blk)
        return JSONResponse(status_code=code, content=payload)
    return Response(data, media_type=decl[name], headers={"Content-Disposition": f"attachment; filename*=UTF-8''{name}", "X-Content-Type-Options": "nosniff",
                                                          "Content-Security-Policy": "sandbox", "Cache-Control": "no-store", "X-Content-SHA256": hashlib.sha256(data).hexdigest()})


# ── 15-dic · LLM local en los entornos (Andromeda.complete en páginas y utilidades por entorno) ──
async def _run_env(request: Request, aid: str, base: str, model: str, messages: list[dict], tokens: int) -> dict:
    from app.control_plane.queries import complete_artifact

    async def complete(_outcome):
        return await _envllm.run(base, model, messages, tokens)

    from app.providers.base import ProviderError
    try:
        return await complete_artifact(getattr(request.app.state, "event_log", None), aid, complete)
    except (ProviderError, httpx.HTTPError) as exc:                    # motor parado o modelo que no carga: aviso claro, no un 500
        raise HTTPException(503, f"el modelo «{model}» no responde: {str(exc)[:200] or type(exc).__name__}") from exc


def _env_model(request: Request, requested) -> tuple[str, str]:
    from app.providers import single_model
    reg = getattr(request.app.state, "registry", None)
    disponibles = [*(getattr(reg, "available_models", None) or []), *_envllm.provider_models()]
    model = _envllm.pick_model(str(requested or "") or None, disponibles, single_model.get_active())
    if not model:
        raise HTTPException(409, "no hay ningún modelo de chat disponible: instala uno en Modelos o arranca Ollama")
    return request.app.state.settings.ollama_base_url, model


@router.post("/{aid}/page/complete")
async def page_complete(aid: str, request: Request) -> JSONResponse:
    """LLM local para la página (`Andromeda.complete`). Solo si la página lo declara (`llm: true`); sin herramientas ni red; con topes."""
    art = _page_art(aid)
    if not art["content"].get("llm"):
        raise HTTPException(403, "la página no declara el uso del LLM (llm: true)")
    b = await _body(request)
    try:
        msgs = _envllm.page_messages(b.get("prompt"), b.get("messages"))
    except _envllm.EnvLLMError as exc:
        raise HTTPException(400, str(exc)) from exc
    if not _envllm.rate_ok(aid):
        raise HTTPException(429, "demasiadas peticiones de esta página; espera un minuto")
    base, model = _env_model(request, b.get("model"))
    return JSONResponse(await _run_env(request, aid, base, model, msgs, _envllm.max_tokens(b.get("max_tokens"))))


@router.post("/{aid}/assist")
async def env_assist(aid: str, request: Request) -> JSONResponse:
    """Utilidad de IA propia del tipo de entorno (lista en `artifacts/env_llm.UTILITIES`). El tipo sale del almacén. Devuelve una PROPUESTA:
    `text` y, si es aplicable, `ops` ya ensayadas contra `base_revision` + `preview` (antes/después). No guarda nada."""
    try:
        art = store().get(aid)
    except ArtifactError as exc:
        raise _err(exc) from exc
    b = await _body(request)
    sel = b.get("selection") if isinstance(b.get("selection"), str) else ""
    util, inst = str(b.get("utility") or ""), b.get("instruction") if isinstance(b.get("instruction"), str) else ""
    base_out = {"utility": b.get("utility"), "type": art["type"], "base_revision": art["revision"]}
    contenido, muestra, probar = art["content"], None, None
    try:
        target = _target(art, b.get("target"))
        entero = _uops._grid(contenido, target) if art["type"] == "sheet" else ""       # celdas con su nombre, no el JSON
        entero = entero or json.dumps(contenido, ensure_ascii=False)
        directo = _envllm.utility_messages(art["type"], util, entero, sel, inst)                                     # valida utilidad e instrucción
        if art["type"] == "sheet" and target:
            directo[1]["content"] += f"\nCelda o rango activo: {target['range']}"
        if art["type"] == "data":
            muestra, probar = await _data_probe(contenido)
        suelta = sel.strip() and target is None and art["type"] != "sheet"          # texto seleccionado sin decir dónde está: solo respuesta
        p = None if suelta else _uops.plan(art["type"], util, contenido, target=target, instruction=inst.strip(), sample=muestra)
        p = p if p and p.body.strip() else None                                     # nada escrito todavía: la utilidad contesta como siempre
        msgs = _uops.messages(p) if p else directo
    except (_envllm.EnvLLMError, ValueError) as exc:
        raise HTTPException(400, str(exc)) from exc
    if not _envllm.rate_ok(aid):
        raise HTTPException(429, "demasiadas peticiones; espera un minuto")
    base, model = _env_model(request, b.get("model"))
    r = await _run_env(request, aid, base, model, msgs, p.tokens if p else _envllm.MAX_TOKENS_TOP // 2)
    if art["type"] == "design" and util == "a11y":                     # contraste y tamaño se CALCULAN; el texto del modelo es el comentario
        arreglos = _uops.a11y_fixes(contenido)
        res = _uops._ensayo("design", contenido, [o for o, _ in arreglos], [v for _, v in arreglos], 0) if arreglos else {"ops": [], "preview": [], "skipped": 0, "reason": "no_change"}
        return JSONResponse({**r, **base_out, **res})
    if p is None:
        return JSONResponse({**r, **base_out, "ops": [], "preview": [], "skipped": 0,
                             "reason": "needs_cell" if (art["type"], util) == ("sheet", "formula") else "text_only"})
    res = await asyncio.to_thread(_uops.build, p, contenido, r["text"], truncated=bool(r.get("truncated")), lang=str(b.get("lang") or "es"), check_sql=probar)
    return JSONResponse({**r, **base_out, **res})


def _skills_excluded(art: dict) -> set[str]:
    from app.platform_support.paths import data_dir
    from app.skills.router import SkillExclusions
    return SkillExclusions(data_dir()).excluded_for(project=art.get("project_id") or None)


@router.post("/{aid}/generate")
async def generate(aid: str, request: Request) -> StreamingResponse:
    """Lo que se pide en el entorno, hecho en el artefacto (`artifacts/gen`). Eventos SSE: phase, delta, text y un solo done | error.
    Cerrar la conexión cancela sin tocar nada. En incógnito no está disponible: guardaría una revisión."""
    from app.artifacts.gen import service
    try:
        art = store().get(aid)
        b = await _body(request)
        if b.get("incognito"):
            raise HTTPException(403, "en incógnito no se modifican artefactos")
        body = service.parse_body(art, b)
    except (ArtifactError, ValueError) as exc:
        raise _err(exc) from exc
    if not _envllm.rate_ok(aid):
        raise HTTPException(429, "demasiadas peticiones; espera un minuto")
    try:
        body["skill"] = await asyncio.to_thread(service.skill_for, getattr(request.app.state, "skill_registry", None), art["type"], body["ask"], _skills_excluded(art))
    except Exception:                                    # noqa: BLE001 — una skill rota no impide crear
        body["skill"] = ""
    base, model = _env_model(request, b.get("model"))
    log = getattr(request.app.state, "event_log", None)

    async def run(msgs: list[dict], tokens: int, **kw) -> dict:
        from app.control_plane.queries import complete_artifact

        async def complete(_outcome):
            return await _envllm.run(base, model, msgs, tokens, **kw)
        return await complete_artifact(log, aid, complete)

    def explain(exc: Exception) -> str:
        return f"«{model}»: {str(exc)[:200] or type(exc).__name__}"

    async def eventos():
        limite = await _envllm.input_limit(base, model)
        from app.providers.vision import is_vision_model, measured_failed
        ve = is_vision_model(model) and not measured_failed(model)            # solo el modelo en uso: cargar otro para mirar echaría a este de la memoria

        async def mira(msgs: list[dict], tokens: int, schema: dict | None, temperature: float) -> dict:
            return await run(msgs, tokens, fmt=schema, temperature=temperature)
        async for ev in service.stream(store(), art, body, run, limite, explain, mira if ve else None):
            yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
    return StreamingResponse(eventos(), media_type="text/event-stream", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


def _target(art: dict, ref) -> dict | None:
    """Dónde está la persona (bloque, celda, diapositiva). Si la referencia ya no encaja, se trabaja sobre el artefacto entero."""
    from app.artifacts import selection as _sel
    if not isinstance(ref, dict):
        return None
    try:
        return _sel.parse_ref(art, {**ref, "base_revision": art["revision"]})
    except ValueError:
        return None


async def _data_probe(content: dict):
    """(muestra, comprobador de consultas) de una fuente de archivo; (None, None) si es MCP o no se puede leer."""
    from app.agent.data_sql import run_query
    from app.core.workspace import get_workspace_root
    from app.execution.tools import ToolError
    src, sheet, root = str(content.get("source") or ""), content.get("sheet"), get_workspace_root()
    if src.startswith("mcp:"):
        return None, None

    def probar(sql: str) -> None:
        try:
            run_query(root, src, sql, sheet)
        except ToolError as exc:
            raise ValueError(str(exc)) from exc
    try:
        return await asyncio.to_thread(run_query, root, src, "SELECT * FROM data LIMIT 5", sheet), probar
    except ToolError:
        return None, None


@router.post("/{aid}/data/ask")
async def data_ask(aid: str, request: Request) -> JSONResponse:
    """Pregunta en lenguaje natural sobre la fuente de un panel de datos: el modelo escribe un SELECT, se ejecuta en solo lectura
    (`agent.data_sql.run_query`) y el modelo responde con el resultado. Solo fuentes de archivo del proyecto (las MCP pasan por su aprobación)."""
    from app.agent.data_sql import run_query
    from app.execution.tools import ToolError
    from app.core.workspace import get_workspace_root
    try:
        art = store().get(aid)
    except ArtifactError as exc:
        raise _err(exc) from exc
    if art["type"] != "data":
        raise HTTPException(400, "solo los paneles de datos admiten preguntas")
    src, sheet = str(art["content"].get("source") or ""), art["content"].get("sheet")
    if not src or src.startswith("mcp:"):
        raise HTTPException(400, "elige primero un archivo del proyecto como fuente")
    b = await _body(request)
    try:
        q = _envllm.check_question(b.get("question"))
    except _envllm.EnvLLMError as exc:
        raise HTTPException(400, str(exc)) from exc
    if not _envllm.rate_ok(aid):
        raise HTTPException(429, "demasiadas peticiones; espera un minuto")
    root = get_workspace_root()
    try:
        muestra = await asyncio.to_thread(run_query, root, src, "SELECT * FROM data LIMIT 5", sheet)
    except ToolError as exc:
        raise HTTPException(400, str(exc)) from exc
    base, model = _env_model(request, b.get("model"))
    sql, err, res = "", "", None
    for _ in range(2):                                       # un reintento con el error de la primera consulta
        gen = await _run_env(request, aid, base, model, _envllm.ask_sql_messages(q, muestra["columns"], muestra["data"], err, sql), 400)
        try:
            sql = _envllm.extract_sql(gen["text"])
            res = await asyncio.to_thread(run_query, root, src, sql, sheet)
            break
        except (_envllm.EnvLLMError, ToolError) as exc:
            err = str(exc)
    if res is None:
        raise HTTPException(422, f"no se pudo responder con una consulta válida: {err[:300]}")
    ans = await _run_env(request, aid, base, model, _envllm.ask_answer_messages(q, sql, res["columns"], res["data"], res["truncated"]), 400)
    return JSONResponse({"question": q, "sql": sql, "columns": res["columns"], "rows": res["data"][:_envllm.ASK_ROWS],
                         "truncated": bool(res["truncated"]) or len(res["data"]) > _envllm.ASK_ROWS, "answer": ans["text"], "model": model})


@router.post("/{aid}/sheet/fill")
async def sheet_fill(aid: str, request: Request) -> JSONResponse:
    """Rellena una columna con IA fila a fila (máx. 50 filas por tanda). Devuelve una PROPUESTA de operaciones `cell_set`; no guarda nada."""
    from app.artifacts.sheet_engine import evaluate_book
    try:
        art = store().get(aid)
    except ArtifactError as exc:
        raise _err(exc) from exc
    if art["type"] != "sheet":
        raise HTTPException(400, "solo las hojas admiten rellenar columnas")
    b = await _body(request)
    content = art["content"]
    v2 = content.get("version") == 2
    name = b.get("sheet") if isinstance(b.get("sheet"), str) and v2 else None
    try:
        col, first, last = int(b.get("column")), int(b.get("from_row")), int(b.get("to_row"))
        hr = int(b.get("header_rows", 1))
    except (TypeError, ValueError) as exc:
        raise HTTPException(400, "column, from_row y to_row deben ser enteros (base 0)") from exc
    try:
        plan = _envllm.fill_plan(evaluate_book(content), name, col, max(0, min(hr, 10)), first, last)
        msgs = _envllm.fill_messages(b.get("instruction"), plan)
    except _envllm.EnvLLMError as exc:
        raise HTTPException(400, str(exc)) from exc
    if not _envllm.rate_ok(aid):
        raise HTTPException(429, "demasiadas peticiones; espera un minuto")
    base, model = _env_model(request, b.get("model"))
    r = await _run_env(request, aid, base, model, msgs, _envllm.MAX_TOKENS_TOP)
    ops = [{"op": "cell_set", **o} for o in _envllm.parse_fill(r["text"], plan, col, v2)]
    return JSONResponse({"ops": ops, "asked": len(plan["rows"]), "filled": len(ops), "model": model, "truncated": r["truncated"]})


# ── ART2-025 · comprobaciones y «arreglar con IA» ──
@router.get("/{aid}/check")
async def check_get(aid: str) -> JSONResponse:
    try:
        s = store()
        return JSONResponse(_check.check(s.get(aid), s))
    except ArtifactError as exc:
        raise _err(exc) from exc


@router.get("/{aid}/check/preview.png")
async def check_preview(aid: str, index: int = 0) -> Response:
    try:
        png = _check.preview_png(store().get(aid), index)
    except ArtifactError as exc:
        raise _err(exc) from exc
    if png is None:
        raise HTTPException(404, "este tipo no tiene vista previa")
    return Response(png, media_type="image/png", headers={"X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox", "Cache-Control": "no-store",
                                                          "X-Preview": "approximate"})


@router.post("/{aid}/fix")
async def fix(aid: str) -> JSONResponse:
    """«Arreglar con IA»: devuelve el prompt para el chat (el agente corrige con artifact_patch) y cuenta el intento; tope de 3."""
    try:
        return JSONResponse(_check.begin_fix(store(), aid))
    except ArtifactError as exc:
        raise _err(exc) from exc


# ── ART2-024 · paneles de datos ──
@router.get("/{aid}/data/status")
async def data_status(aid: str) -> JSONResponse:
    s = store()
    try:
        art = s.get(aid)
    except ArtifactError as exc:
        raise _err(exc) from exc
    if art["type"] != "data":
        raise HTTPException(400, "solo los paneles de datos tienen estado")
    f = s._d(aid) / "data_cache.json"                                                                # noqa: SLF001
    cache = json.loads(f.read_text(encoding="utf-8")) if f.exists() else None
    return JSONResponse(_prov.panel_status(art["content"], cache))


def _live_tool(request: Request, server: str, tool: str):
    mgr = getattr(request.app.state, "mcp_manager", None)
    t = mgr.find_tool(server, tool) if mgr is not None else None
    if t is None:
        raise HTTPException(404, "esa herramienta MCP no está disponible ahora")
    return t


@router.post("/{aid}/data/sources/{sid}/approve")
async def source_approve(aid: str, sid: str, request: Request) -> JSONResponse:
    """La PERSONA aprueba (o reaprueba, tras ver la diferencia) una herramienta MCP como fuente. La definición se lee del servidor vivo."""
    b = await _body(request)
    server, tool = str(b.get("server") or ""), str(b.get("tool") or "")
    live = _live_tool(request, server, tool)
    try:
        return JSONResponse(_prov.McpSources(store(), aid).approve(sid, server, live, str(b.get("profile") or ""), approved_by="user"))
    except (ArtifactError, _prov.ProvenanceError) as exc:
        raise _err(exc) from exc


@router.post("/{aid}/data/sources/{sid}/check")
async def source_check(aid: str, sid: str, request: Request) -> JSONResponse:
    b = await _body(request)
    server, tool = str(b.get("server") or ""), str(b.get("tool") or "")
    live = _live_tool(request, server, tool)
    try:
        return JSONResponse(_prov.McpSources(store(), aid).check(sid, server, live, str(b.get("profile") or "")))
    except ArtifactError as exc:
        raise _err(exc) from exc


# ── ART2-029 · informe de sesión ──
@router.post("/session-report")
async def session_report(request: Request) -> JSONResponse:
    """Crea (o actualiza en el sitio, con `artifact_id`) el informe de un punto de control de Code. Solo lee los cambios; nada se ejecuta."""
    from app.artifacts import session_report as _sr
    from app.routes import code as _code
    b = await _body(request)
    try:
        cp = int(b.get("cp"))
        data = _sr.collect(_code._store(str(b.get("folder") or "")), cp)                              # noqa: SLF001
        if not data["files"]:
            raise HTTPException(404, "ese punto de control no tiene cambios")
        art = _sr.publish(store(), data, b.get("artifact_id"), str(b.get("title") or "Informe de sesión"))
    except HTTPException:
        raise
    except (ArtifactError, ValueError, TypeError, _pk.PageError) as exc:
        raise _err(exc) from exc
    return JSONResponse({"id": art["id"], "revision": art["revision"], "files": len(data["files"])})


# ── ART2-030 · ramas ──
@router.post("/branch")
async def branch(request: Request) -> JSONResponse:
    """Bifurca los artefactos tocados al ramificar una conversación. Devuelve {mapping: {original: copia}, skipped}."""
    b = await _body(request)
    try:
        return JSONResponse(branching.fork_many(store(), b.get("ids"), conversation=str(b.get("conversation") or ""), message=str(b.get("message") or ""),
                                                index=int(b.get("index") or 0)))
    except (branching.BranchError, ValueError) as exc:
        raise _err(exc) from exc


@router.get("/{aid}/lineage")
async def lineage(aid: str) -> JSONResponse:
    try:
        return JSONResponse(branching.lineage(store(), aid))
    except ArtifactError as exc:
        raise _err(exc) from exc
