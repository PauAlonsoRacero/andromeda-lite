"""studio.py — /api/studio: temas, marcas, Blueprint, control visual y complementos de los entornos.

La interfaz llama a los motores por aquí; el agente, por sus herramientas (`artifacts/tools.py`). Las dos entradas usan las mismas funciones.
Nada sale de la máquina: las únicas descargas son los complementos, cuando la persona pulsa el botón y la red está permitida.

 GET  /catalog                         temas, marcas, diseños de sección, plantillas de lienzo e iconos
 GET|POST /brands · PUT|DELETE /brands/{id}
 POST /style/clone                     colores y tema de una captura (no guarda nada)
 POST /sources                         qué hay dentro de un archivo adjunto (páginas, pestañas, diapositivas), sin guardarlo
 POST /blueprint · /blueprint/check · /blueprint/relayout · /assemble
 GET  /{aid}/check · /view · /diff     medición, imagen de una sección y comparación con otra revisión
 GET  /{aid}/slide · /chart            una diapositiva con tema, o un gráfico de un documento o de una hoja, como SVG
 GET|PUT|DELETE /{aid}/guide           la guía de diseño (DESIGN.md) que manda sobre él · POST /guide/fix lo lleva a ella
 POST /{aid}/directions                tres estilos con su primera vista dibujada · POST /{aid}/design cambios de la barra de diseño en una página
 POST /{aid}/slide                     dibuja una diapositiva con cambios sin guardar
 POST /{aid}/improve                   corrige y vuelve a medir (SSE) · POST /{aid}/restyle · /send · /cut · /canvas · GET /{aid}/redline
 GET  /{aid}/panel · POST /{aid}/panel qué se puede crear a partir de lo abierto y crearlo (SSE): resumen a dos voces, pieza interactiva o boceto
 GET|DELETE /{aid}/briefing · GET /{aid}/briefing/audio  el resumen hablado guardado
 POST /data/profile · GET /{aid}/data/parquet
 GET  /packs · POST|DELETE /packs/{id}"""
from __future__ import annotations

import asyncio
import base64
import json
import re
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from app.artifacts import aci, env_bridge, visual
from app.artifacts import env_llm as _envllm
from app.artifacts.gen.base import GenError
from app.artifacts.store import ArtifactError, Conflict, NotFound
from app.artifacts.tools import store
from app.control_plane import studio as S
from app.environments import blueprint as B
from app.environments import brand_kit
from app.environments import design_system as D
from app.environments import packs as P
from app.execution.tools import ToolError
from app.platform_support import paths as _paths
from app.vision import core
from app.vision import packs as VP

router = APIRouter(prefix="/api/studio", tags=["Entornos"])
MAX_SHOT = 12_000_000
_IMG = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox"}


def _err(exc: Exception) -> HTTPException:
    if isinstance(exc, Conflict):
        return HTTPException(409, "el artefacto cambió mientras tanto: vuelve a intentarlo")
    return HTTPException(404 if isinstance(exc, NotFound) else 400, str(exc)[:400])


async def _body(request: Request, *, saves: bool = False) -> dict:
    try:
        b = await request.json()
    except ValueError:
        b = {}
    b = b if isinstance(b, dict) else {}
    if saves and b.get("incognito"):
        raise HTTPException(403, "en incógnito no se guardan artefactos")
    return b


async def _do(fn, *a, **k):
    """El trabajo pesado (dibujar, medir, montar) fuera del bucle de eventos y con los errores de los motores como respuestas claras."""
    try:
        return await asyncio.to_thread(fn, *a, **k)
    except (ArtifactError, ToolError, ValueError) as exc:
        raise _err(exc) from exc


def _brands() -> D.BrandStore:
    return D.BrandStore(_paths.data_dir())


def _style(b: dict) -> D.Style:
    """Tema y marca elegidos; la marca manda sobre el tema."""
    marca = _brands().get(str(b["brand"])) if b.get("brand") else None
    return D.resolve(str(b["theme"]) if b.get("theme") else None, marca, b.get("tokens") if isinstance(b.get("tokens"), dict) else None)


def _file(data: bytes, mime: str, name: str, project: str = "") -> Response:
    from app.core.egress_bridge import EgressBlocked, bridge, http_error
    try:
        bridge().guard_download(name, data, project=project or "artifacts")
    except EgressBlocked as blk:
        code, payload = http_error(blk)
        return JSONResponse(status_code=code, content=payload)
    return Response(data, media_type=mime, headers={**_IMG, "Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})


# ── estilo ──
@router.get("/catalog")
def catalog() -> JSONResponse:
    from app.environments.design_templates import EXAMPLES, FIELDS
    from app.environments.layers import ICONS, PRESETS
    return JSONResponse({"themes": D.catalog(), "brands": _brands().list(), "layouts": list(B.LAYOUT_IDS), "envs": list(B.ENVS), "icons": ICONS, "fonts": list(D.FONTS),
                         "canvas": [{"id": k, "size": PRESETS.get(k), "example": v} for k, v in EXAMPLES.items()], "canvas_fields": FIELDS})


@router.get("/brands")
def brands() -> JSONResponse:
    return JSONResponse({"brands": _brands().list()})


@router.post("/brands")
async def brand_new(request: Request) -> JSONResponse:
    return JSONResponse(await _do(_brands().put, (await _body(request)).get("brand") or {}))


@router.put("/brands/{bid}")
async def brand_put(bid: str, request: Request) -> JSONResponse:
    b = await _body(request)
    try:
        return JSONResponse(await asyncio.to_thread(_brands().put, b.get("brand") or {}, bid, b.get("revision")))
    except D.DesignSystemError as exc:
        raise HTTPException(409 if str(exc).startswith("conflicto") else 400, str(exc)) from exc


@router.delete("/brands/{bid}")
async def brand_del(bid: str) -> JSONResponse:
    await _do(_brands().delete, bid)
    return JSONResponse({"ok": True})


def _image(b: dict, key: str = "image") -> bytes:
    v = b.get(key)
    if not isinstance(v, str) or len(v) > MAX_SHOT * 4 // 3 + 100:
        raise ValueError("falta la imagen o pesa demasiado (máximo 12 MB)")
    try:
        return base64.b64decode(v.split(",", 1)[-1], validate=True)
    except ValueError as exc:
        raise ValueError("la imagen no se pudo leer") from exc


@router.post("/style/clone")
async def style_clone(request: Request) -> JSONResponse:
    """Colores, tema más cercano y composición de una captura; o, si es un archivo de PowerPoint o Word, los de su tema y el logotipo de su patrón.
    Devuelve una propuesta de marca: la guarda la persona si quiere."""
    b = await _body(request)
    nombre = str(b.get("name") or "")[:60]
    if Path(str(b.get("file_name") or "")).suffix.lower() in brand_kit.EXTS:
        return JSONResponse(await _do(lambda: brand_kit.extract(_image(b), name=nombre or Path(str(b["file_name"])).stem[:60])))
    return JSONResponse(await _do(lambda: core.screenshot_to_craft(_image(b), name=nombre or "Estilo de captura")))


# ── archivos adjuntos ──
def _attached(f: dict) -> tuple[str, bytes]:
    try:
        return str(f.get("name") or "archivo")[:200], base64.b64decode(str(f.get("data") or "").split(",", 1)[-1], validate=True)
    except ValueError as exc:
        raise ValueError("el archivo no se pudo leer") from exc


@router.post("/sources")
async def sources(request: Request) -> JSONResponse:
    """Abre un archivo adjunto y dice qué partes tiene. Así un PDF escaneado o un Excel dañado se saben al adjuntarlo y no al final."""
    from app.environments import file_slicer as F
    b = await _body(request)
    return JSONResponse(await _do(lambda: {"parts": F.outline(F.read(*_attached(b)))[:200]}))


# ── panel «Crear» ──
@router.get("/{aid}/panel")
async def panel_info(aid: str, request: Request, lang: str = "es") -> JSONResponse:
    """Con qué cuenta esta máquina: si hay voces para leer en alto y si hay un modelo que vea bocetos."""
    from app.control_plane import studio_panel as SP
    from app.media import duo
    b = await _do(SP.briefing, store(), aid)
    par = await _do(duo.pair, _paths.data_dir(), lang[:2])
    return JSONResponse({"voices": par[0].engine if par else "", "vision": _seer(request), "briefing": b})


@router.post("/{aid}/panel")
async def panel(aid: str, request: Request) -> StreamingResponse:
    """{action: audio | interactive | sketch, kind?, target?, minutes?, focus?, files?, image?, model?}. Lo abierto no cambia: lo que sale es nuevo."""
    from app.control_plane import studio_panel as SP
    from app.media import duo
    b = await _body(request, saves=True)
    art = await _do(store().get, aid)
    if b.get("action") not in SP.ACTIONS:
        raise HTTPException(400, "acción desconocida")
    adjuntos = await _do(lambda: [_attached(f) if f.get("data") else (str(f.get("name") or "texto.txt")[:200], str(f.get("text") or "").encode("utf-8")) for f in (b.get("files") if isinstance(b.get("files"), list) else [])[:10]
                                  if isinstance(f, dict)])
    if not _envllm.rate_ok(aid):
        raise HTTPException(429, "demasiadas peticiones; espera un minuto")
    call = see = None
    foto, model, limite = b"", "", 0
    if b["action"] == "sketch":
        foto = await _do(_image, b)
        model = _seer(request)
        if not model:
            raise HTTPException(409, "no_vision")
        see = _runner(request, aid, model)
    else:
        call, model, base = _call(request, aid, b.get("model"))
        limite = await _envllm.input_limit(base, model)
    datos = _paths.data_dir()

    async def eventos():
        async for ev in SP.run(store(), art, b, call=call, see=see, files=adjuntos, image=foto, limit=limite, voices=lambda lang: duo.voices_for(datos, lang), explain=lambda e: f"«{model}»: {str(e) or type(e).__name__}"):
            yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
    return StreamingResponse(eventos(), media_type="text/event-stream", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@router.get("/{aid}/briefing")
async def briefing_get(aid: str) -> JSONResponse:
    from app.control_plane import studio_panel as SP
    return JSONResponse({"briefing": await _do(SP.briefing, store(), aid)})


@router.get("/{aid}/briefing/audio")
async def briefing_audio(aid: str) -> Response:
    from app.control_plane import studio_panel as SP
    return _file(await _do(SP.briefing_audio, store(), aid), "audio/wav", "resumen.wav")


@router.delete("/{aid}/briefing")
async def briefing_del(aid: str) -> JSONResponse:
    from app.control_plane import studio_panel as SP
    await _do(SP.forget_briefing, store(), aid)
    return JSONResponse({"removed": True})


# ── Blueprint ──
def _call(request: Request, aid: str, model_req) -> tuple[S.Call, str, str]:
    from app.providers import single_model
    reg = getattr(request.app.state, "registry", None)
    disponibles = [*(getattr(reg, "available_models", None) or []), *_envllm.provider_models()]
    model = _envllm.pick_model(str(model_req or "") or None, disponibles, single_model.get_active())
    if not model:
        raise HTTPException(409, "no hay ningún modelo de chat disponible: instala uno en Modelos o arranca Ollama")
    return _runner(request, aid, model), model, request.app.state.settings.ollama_base_url


def _runner(request: Request, aid: str, model: str) -> S.Call:
    base, log = request.app.state.settings.ollama_base_url, getattr(request.app.state, "event_log", None)

    async def call(msgs: list[dict], tokens: int, schema: dict | None, temperature: float) -> dict:
        from app.control_plane.queries import complete_artifact

        async def complete(_outcome):
            return await _envllm.run(base, model, msgs, tokens, fmt=schema, temperature=temperature)
        return await complete_artifact(log, aid, complete)
    return call


def _seer(request: Request) -> str:
    """El modelo de visión instalado que mejor cabe en esta máquina, o vacío."""
    from app.providers.vision import pick_vision_model
    hw = getattr(request.app.state, "hardware", None)
    mem = max(float(getattr(hw, "total_vram_gb", 0) or 0), float(getattr(hw, "ram_total_gb", 0) or 0) * 0.7)
    return core.pick_critic(list(getattr(getattr(request.app.state, "registry", None), "available_models", None) or []), mem, pick_vision_model)["model"] or ""


def _present(bp: B.Blueprint, st: D.Style) -> dict:
    """El Blueprint para el editor: avisos, a qué diseños puede pasar cada sección sin inventar nada y su miniatura."""
    from app.environments import scene
    from app.environments.layers import svg_from_board
    return {"blueprint": bp.model_dump(exclude_defaults=True) | {"env_type": bp.env_type, "title": bp.title, "lang": bp.lang}, "warnings": B.lint(bp),
            "options": {s.id: [k for k in B.LAYOUT_IDS if B.can_use(s, k)] for s in bp.sections},
            "previews": {s.id: svg_from_board(scene.compose(s.model_dump(), st, 640, 360, lang=bp.lang, id=s.id, logo=False).board) for s in bp.sections}}


@router.post("/blueprint")
async def blueprint(request: Request) -> JSONResponse:
    """Encargo → Blueprint para revisar antes de montar. `draft: true` lo hace sin modelo, solo con lo escrito."""
    from app.providers.base import ProviderError
    b = await _body(request)
    env, ask = str(b.get("env_type") or ""), str(b.get("ask") or "").strip()
    if not ask or len(ask) > S.ASK_MAX:
        raise HTTPException(400, f"escribe qué quieres (1–{S.ASK_MAX} caracteres)")
    if env not in B.ENVS:
        raise HTTPException(400, "entorno desconocido")
    st = await _do(_style, b)
    kw: dict = {"lang": str(b.get("lang") or "")[:2], "audience": str(b.get("audience") or "")[:200], "theme": b.get("theme") or None, "brand": b.get("brand") or None}
    if env == "data":
        from app.artifacts.kinds import data as K
        from app.core.workspace import get_workspace_root
        src, root = str(b.get("source") or ""), get_workspace_root()
        perfil = await _do(K.profile, root, src, b.get("sheet") or None)
        from app.artifacts.gen.service import probe
        kw |= {"source": src, "columns": S.columns_text(perfil), "probe": probe(root, src, b.get("sheet") or None)}
    else:
        adjuntos = [f for f in (b.get("files") if isinstance(b.get("files"), list) else [])[:20] if isinstance(f, dict)]

        def contexto() -> str:
            from app.environments import file_slicer as F
            trozos = [s for f in adjuntos if isinstance(f.get("data"), str) for s in F.read(*_attached(f))]
            return "\n\n".join([*(f"--- {str(f.get('name'))[:200]} ---\n{f['text']}" for f in adjuntos if isinstance(f.get("text"), str)),
                                *([F.render(F.select(trozos, ask, 60_000), trozos)] if trozos else [])])
        kw["context"] = (await _do(contexto))[:100_000]
    call, model = None, ""
    if b.get("draft") is not True:
        if not _envllm.rate_ok("studio"):
            raise HTTPException(429, "demasiadas peticiones; espera un minuto")
        call, model, base = _call(request, "studio", b.get("model"))
        kw["context"] = kw.get("context", "")[: await _envllm.input_limit(base, model)]
    import httpx
    try:
        bp = await S.plan(call, env, ask, **kw)
    except (ProviderError, httpx.HTTPError) as exc:
        raise HTTPException(503, f"el modelo «{model}» no responde: {str(exc)[:200] or type(exc).__name__}") from exc
    except GenError as exc:
        raise HTTPException(422, "El modelo no ha conseguido un esquema válido. Prueba otra vez o con un modelo más grande.") from exc
    except ValueError as exc:
        raise _err(exc) from exc
    return JSONResponse({**await _do(_present, bp, st), "model": model})


@router.post("/blueprint/check")
async def blueprint_check(request: Request) -> JSONResponse:
    """Valida lo que la persona ha cambiado en el editor y devuelve avisos, opciones y miniaturas."""
    b = await _body(request)
    return JSONResponse(await _do(lambda: _present(B.parse(b.get("blueprint")), _style(b))))


@router.post("/blueprint/relayout")
async def blueprint_relayout(request: Request) -> JSONResponse:
    """Cambia el diseño de una sección conservando su contenido; si haría falta inventar datos, lo dice."""
    b = await _body(request)

    def cambia() -> dict:
        bp = B.parse(b.get("blueprint"))
        i = next((k for k, s in enumerate(bp.sections) if s.id == b.get("section")), None)
        if i is None:
            raise ValueError("esa sección no existe")
        secs = [s.model_dump(exclude_defaults=True) for s in bp.sections]
        secs[i] = B.relayout(bp.sections[i], str(b.get("layout_id") or "")).model_dump(exclude_defaults=True)
        return _present(B.parse({**bp.model_dump(exclude_defaults=True), "env_type": bp.env_type, "title": bp.title, "sections": secs}), _style(b))
    return JSONResponse(await _do(cambia))


@router.post("/assemble")
async def assemble(request: Request) -> JSONResponse:
    """Monta el Blueprint: artefacto nuevo o, con `id`, el que está abierto (una revisión que se puede deshacer)."""
    b = await _body(request, saves=True)

    def monta() -> dict:
        from app.artifacts import assemble as A
        from app.artifacts import gen
        bp, st, s = B.parse(b.get("blueprint")), _style(b), store()
        preset = str(b.get("preset") or "") or None
        if not b.get("id"):
            return aci.assemble(s, bp, st, preset=preset, actor="user", project_id=b.get("project_id"))
        art = s.get(str(b["id"]))
        if art["type"] != bp.env_type:
            raise ValueError("el esquema es de otro tipo de entorno")
        nuevo = A.build(bp, st, preset=preset)
        from app.artifacts import contract
        ops = gen.diff_ops(art["content"], nuevo)
        contract.dry_run(art["type"], art["content"], ops)
        return s.patch(art["id"], art["revision"], ops, actor="user")
    return JSONResponse(await _do(monta))


# ── datos ──
@router.post("/data/profile")
async def data_profile(request: Request) -> JSONResponse:
    from app.artifacts.kinds import data as K
    from app.core.workspace import get_workspace_root
    b = await _body(request)
    return JSONResponse(await _do(K.profile, get_workspace_root(), str(b.get("source") or ""), b.get("sheet") or None))


@router.get("/{aid}/data/parquet")
async def data_parquet(aid: str, widget: str = "") -> Response:
    """El archivo entero, o el resultado completo de una consulta del panel, en Parquet con Zstandard."""
    from app.agent.data_sql import to_parquet
    from app.core.workspace import get_workspace_root

    def saca() -> tuple[bytes, str]:
        art = store().get(aid)
        c = art["content"]
        if art["type"] != "data" or not c.get("source") or str(c["source"]).startswith("mcp:"):
            raise ValueError("este panel no lee un archivo del proyecto")
        w = next((w for w in c["widgets"] if w["id"] == widget), None) if widget else None
        if widget and w is None:
            raise ValueError("ese gráfico no existe")
        return to_parquet(get_workspace_root(), c["source"], w["sql"] if w else "SELECT * FROM data", c.get("sheet")), f"{Path(c['source']).stem}{'-' + widget if widget else ''}.parquet"
    data, name = await _do(saca)
    return _file(data, "application/vnd.apache.parquet", name)


# ── complementos ──
def _pack(pid: str) -> P.Pack:
    return next((p for p in (P.TYPST, P.TYPST_PACKAGES) if p.id == pid), None) or VP.get(pid)


@router.get("/packs")
def packs() -> JSONResponse:
    return JSONResponse({"packs": [*({**P.status(p), "fallback": "reportlab"} for p in (P.TYPST, P.TYPST_PACKAGES)), *VP.catalog()]})


@router.post("/packs/{pid}")
async def pack_install(pid: str) -> JSONResponse:
    def pide() -> dict:
        p = _pack(pid)
        s = P.status(p)
        if s["state"] in ("blocked", "manual"):
            raise ValueError(s["note"] or "este complemento no se puede descargar en este equipo")
        P.start(p)
        return P.status(p)
    return JSONResponse(await _do(pide))


@router.delete("/packs/{pid}")
async def pack_remove(pid: str) -> JSONResponse:
    return JSONResponse({"removed": await _do(lambda: P.remove(_pack(pid)))})


# ── un artefacto ──
@router.get("/{aid}/check")
async def check(aid: str, section: str | None = None, rev: int | None = None) -> JSONResponse:
    return JSONResponse(await _do(visual.check, store(), aid, section, revision=rev))


@router.get("/{aid}/view")
async def view(aid: str, section: str | None = None, rev: int | None = None, marks: bool = False, side: int = 1280) -> Response:
    r = await _do(visual.render, store(), aid, section, revision=rev, marks=marks, side=max(160, min(side, 2400)))
    if marks:
        return JSONResponse({"image": "data:image/png;base64," + base64.b64encode(r["png"]).decode(), "marks": r["marks"], "size": r["size"], "method": r["method"]})
    return Response(r["png"], media_type="image/png", headers=_IMG)


@router.get("/{aid}/slide")
async def slide(aid: str, n: int = 0, rev: int | None = None, fields: bool = False) -> Response:
    """Una diapositiva con tema tal como sale en el archivo: el dibujo (SVG) o, con `fields`, las zonas que se pueden editar encima."""
    from app.artifacts import slide_view
    from app.environments.layers import svg_from_board

    def dibuja():
        s = store()
        art = visual.at(s, aid, rev)
        if art["type"] == "docs" and art["content"].get("cover") and n == 0 and not fields:      # la portada del documento, para verla sin exportar
            from app.environments import docs_engine
            return svg_from_board(docs_engine.cover_board({**art["content"], "title": art["content"].get("title") or art["title"]}, D.from_content(art["content"].get("theme"))))
        if art["type"] != "slides" or not 0 <= n < len(art["content"]["slides"]):
            raise ValueError("esa diapositiva no existe")
        c = {**art["content"], "slides": [art["content"]["slides"][n]]}
        e = slide_view.one(c, s.folder(aid) / "assets", n, sum(x["layout"] == "section" for x in art["content"]["slides"][:n + 1]))
        return slide_view.fields(e) if fields else svg_from_board(e.board)
    r = await _do(dibuja)
    if fields:
        return JSONResponse({"fields": r})
    # con la revisión en la dirección el dibujo no cambia nunca: el navegador lo puede guardar mientras dure la sesión
    return Response(r, media_type="image/svg+xml", headers={**_IMG, "Cache-Control": "private, max-age=3600" if rev else "no-store"})


@router.get("/{aid}/chart")
async def chart(aid: str, ref: str, rev: int | None = None) -> Response:
    """Un gráfico tal como sale en el archivo. `ref`: el id del bloque en un documento; «pestaña.gráfico» (desde 0) en una hoja."""
    from app.artifacts import sheet_engine
    from app.environments import scene, sheets_engine
    from app.environments.layers import svg_from_board

    def dibuja() -> str:
        art = visual.at(store(), aid, rev)
        c, spec = art["content"], None
        if art["type"] == "docs":
            spec = next((b["chart"] for b in c["blocks"] if b["type"] == "chart" and b.get("id") == ref), None)
        elif art["type"] == "sheet" and (m := re.fullmatch(r"(\d{1,3})\.(\d{1,2})", ref)):
            hojas = c.get("sheets") or []
            i, j = int(m[1]), int(m[2])
            if i < len(hojas) and j < len(hojas[i].get("charts") or []):
                spec = sheets_engine.chart_data(hojas[i]["charts"][j], sheet_engine.evaluate_book(c)["sheets"][i]["values"])
        if spec is None:
            raise ValueError("ese gráfico no existe")
        return svg_from_board(scene.chart_board(spec, aci.style_of(art), lang=str(c.get("lang") or "es")[:2]))
    return Response(await _do(dibuja), media_type="image/svg+xml", headers={**_IMG, "Cache-Control": "private, max-age=3600" if rev else "no-store"})


@router.get("/{aid}/diff")
async def diff(aid: str, base: int, section: str | None = None, rev: int | None = None) -> JSONResponse:
    r = await _do(visual.diff, store(), aid, section, base, revision=rev)
    return JSONResponse({**{k: v for k, v in r.items() if k != "png"}, "image": "data:image/png;base64," + base64.b64encode(r["png"]).decode()})


@router.post("/{aid}/improve")
async def improve(aid: str, request: Request) -> StreamingResponse:
    """Mide, corrige con el modelo y vuelve a medir (dos vueltas como mucho). `vision: true` pide además la opinión de un modelo de visión instalado."""
    b = await _body(request, saves=True)
    await _do(store().get, aid)
    if not _envllm.rate_ok(aid):
        raise HTTPException(429, "demasiadas peticiones; espera un minuto")
    call, model, base = _call(request, aid, b.get("model"))
    visor = _seer(request) if b.get("vision") is True else ""
    see = _runner(request, aid, visor) if visor else None

    async def eventos():
        try:
            limite = await _envllm.input_limit(base, model)
            async for ev in S.improve(store(), aid, call, see=see, limit=limite):
                yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
        except Exception as exc:                                      # noqa: BLE001 — motor parado: un aviso, no un flujo cortado
            yield f"data: {json.dumps({'type': 'error', 'code': 'model', 'detail': f'«{model}»: {str(exc)[:200] or type(exc).__name__}'}, ensure_ascii=False)}\n\n"
    return StreamingResponse(eventos(), media_type="text/event-stream", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


# ── guía de diseño y barra de diseño ──
@router.get("/{aid}/guide")
async def guide_get(aid: str) -> JSONResponse:
    from app.artifacts import design_guide as DG
    return JSONResponse(await _do(DG.read, store(), aid))


@router.put("/{aid}/guide")
async def guide_put(aid: str, request: Request) -> JSONResponse:
    from app.artifacts import design_guide as DG
    b = await _body(request, saves=True)
    return JSONResponse(await _do(DG.save, store(), aid, b.get("text")))


@router.delete("/{aid}/guide")
async def guide_del(aid: str) -> JSONResponse:
    from app.artifacts import design_guide as DG
    await _do(DG.forget, store(), aid)
    return JSONResponse(await _do(DG.read, store(), aid))


@router.post("/{aid}/guide/fix")
async def guide_fix(aid: str, request: Request) -> JSONResponse:
    """Cambia lo que no sigue la guía por lo más parecido que sí. Una revisión, sin modelo."""
    from app.artifacts import design_guide as DG
    await _body(request, saves=True)
    art, n = await _do(DG.fix, store(), aid)
    return JSONResponse({"artifact": art, "fixed": n})


@router.post("/{aid}/directions")
async def directions(aid: str, request: Request) -> JSONResponse:
    from app.artifacts import design_guide as DG
    b = await _body(request)
    return JSONResponse({"directions": await _do(DG.directions, store(), aid, str(b.get("ask") or "")[:2000])})


@router.post("/{aid}/slide")
async def slide_draft(aid: str, request: Request) -> JSONResponse:
    """Cómo queda una diapositiva con los cambios que aún no se han guardado, con la misma geometría que el archivo. No guarda ni llama al modelo."""
    from app.artifacts import kinds, slide_view
    from app.environments.layers import svg_from_board
    b = await _body(request)

    def dibuja() -> dict:
        s = store()
        art, n, d = s.get(aid), b.get("n"), b.get("slide")
        if art["type"] != "slides" or not isinstance(n, int) or not 0 <= n < len(art["content"]["slides"]) or not isinstance(d, dict):
            raise ValueError("esa diapositiva no existe")
        c = kinds.get("slides").validate({**art["content"], "slides": [d]})
        e = slide_view.one(c, s.folder(aid) / "assets", n, sum(x["layout"] == "section" for x in art["content"]["slides"][:n + 1]))
        return {"svg": svg_from_board(e.board), "fields": slide_view.fields(e)}
    return JSONResponse(await _do(dibuja))


@router.post("/{aid}/design")
async def design_edits(aid: str, request: Request) -> JSONResponse:
    """Guarda en una revisión lo cambiado en una página con la barra de diseño: {base_revision, edits: [{n, text?, style?}]}."""
    from app.artifacts import page_kind
    b = await _body(request, saves=True)

    def guarda() -> dict:
        s = store()
        art = s.get(aid)
        if art["type"] != "page":
            raise ValueError("solo las páginas se guardan por aquí")
        base = b.get("base_revision")
        if base != art["revision"]:
            raise Conflict("", {}, [])
        return s.patch(aid, base, [{"op": "set", "path": "/html", "value": page_kind.edit(art["content"]["html"], b.get("edits"))}], actor="user")
    return JSONResponse(await _do(guarda))


@router.post("/{aid}/restyle")
async def restyle(aid: str, request: Request) -> JSONResponse:
    b = await _body(request, saves=True)
    return JSONResponse(await _do(lambda: aci.restyle(store(), aid, _style(b))))


@router.post("/{aid}/send")
async def send(aid: str, request: Request) -> JSONResponse:
    """Lleva el artefacto, o una sección, a otro entorno con el mismo estilo y la procedencia escrita."""
    b = await _body(request, saves=True)
    return JSONResponse(await _do(lambda: env_bridge.send(store(), aid, str(b.get("to") or ""), section_id=b.get("section") or None, target_id=b.get("target") or None,
                                                          style=_style(b) if b.get("theme") or b.get("brand") else None, preset=b.get("preset") or None)))


@router.get("/{aid}/links")
async def links_get(aid: str) -> JSONResponse:
    """Qué gráficos y tablas están atados a una hoja o a un panel, y a cuáles se pueden atar."""
    from app.artifacts import project_sync as PS

    def lee() -> dict:
        s = store()
        art = s.get(aid)
        return {"links": PS.links(s, aid), "sources": PS.sources(s, project_id=art.get("project_id"))}
    return JSONResponse(await _do(lee))


@router.post("/{aid}/links")
async def links_set(aid: str, request: Request) -> JSONResponse:
    """Ata una pieza a su origen (`source` + `ref`) y la pone al día; sin `source`, la suelta. Sin `target`, pone al día todas."""
    from app.artifacts import project_sync as PS
    b = await _body(request, saves=True)

    def pone() -> dict:
        s, t = store(), b.get("target")
        if t is None:
            return {**PS.refresh(s, aid, actor="user"), "artifact": s.get(aid)}
        if not b.get("source"):
            PS.unlink(s, aid, str(t))
        else:
            PS.link(s, aid, t if isinstance(t, int) and not isinstance(t, bool) else str(t), str(b["source"]), str(b.get("ref") or ""))
        return {"links": PS.links(s, aid), "artifact": s.get(aid)}
    return JSONResponse(await _do(pone))


@router.post("/{aid}/cut")
async def cut(aid: str, request: Request) -> JSONResponse:
    """Quita el fondo de una imagen del lienzo (o deja solo lo que nombra `text`)."""
    b = await _body(request, saves=True)
    return JSONResponse(await _do(lambda: aci.cut_background(store(), aid, str(b.get("section") or ""), str(b.get("layer") or ""), str(b.get("text") or "")[:120], base_revision=b.get("base_revision"))))


@router.post("/{aid}/canvas")
async def canvas(aid: str, request: Request) -> JSONResponse:
    """Añade un lienzo desde una de las cinco plantillas con marca."""
    b = await _body(request, saves=True)

    def pone() -> dict:
        from app.environments.design_templates import template
        s = store()
        art = s.get(aid)
        if art["type"] != "design":
            raise ValueError("solo los diseños tienen lienzos")
        usados = {x["id"] for x in art["content"]["artboards"]}
        nid = next(f"a{n}" for n in range(1, 1000) if f"a{n}" not in usados)
        st = _style(b) if b.get("theme") or b.get("brand") else aci.style_of(art)
        lienzo = template(str(b.get("preset") or ""), st, b.get("content") if isinstance(b.get("content"), dict) else None, id=nid)
        ops = [{"op": "add", "path": "/artboards/-", "value": lienzo}]
        if not art["content"].get("tokens"):
            ops.append({"op": "add", "path": "/tokens", "value": {k: v for k, v in D.css_tokens(st).items() if v.startswith("#")}})
        return s.patch(aid, art["revision"], ops, actor="user")
    return JSONResponse(await _do(pone))


@router.get("/{aid}/redline")
async def redline(aid: str, base: int) -> Response:
    """El documento en Word con lo que cambió desde la revisión `base` como control de cambios."""
    def hace() -> tuple[bytes, str]:
        from app.artifacts.kinds import get, safe_name
        from app.environments.docx_ooxml import redline as marca
        s = store()
        art = s.get(aid)
        if art["type"] != "docs":
            raise ValueError("el control de cambios es de los documentos")
        k, d = get("docs"), s.folder(aid)
        antes, _, _ = k.export({**art, "content": s.revision_content(aid, base)}, "docx", d)
        ahora, _, _ = k.export(art, "docx", d)
        return marca(antes, ahora), safe_name(f"{art['title']} cambios", "docx")
    data, name = await _do(hace)
    return _file(data, "application/vnd.openxmlformats-officedocument.wordprocessingml.document", name)
