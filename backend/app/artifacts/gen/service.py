"""service.py — una petición de principio a fin: contexto → modelo → guardar. Emite eventos para la interfaz y se puede cancelar en cualquier
punto: hasta que el contenido no está validado no se toca el artefacto."""
from __future__ import annotations

import asyncio
import base64
import re
import tempfile
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path

from app.artifacts import gen
from app.artifacts import kinds as _kinds
from app.artifacts import design_guide
from app.artifacts.gen import deep, erase, grid, grounded, whole
from app.artifacts.gen.base import GenError, Job, clip, one_line
from app.artifacts.store import ArtifactError, Conflict

DATA_EXT = (".csv", ".tsv", ".json", ".jsonl", ".parquet", ".xlsx")
_ARCHIVO = re.compile(r"[\w./-]+\.(?:csv|tsv|jsonl?|parquet|xlsx)\b", re.I)
_active: set[str] = set()


def describe_selection(art: dict, ref: dict | None, snippet: str) -> str:
    snippet = one_line(snippet, 300)
    if ref is None:
        return f"«{snippet}»" if snippet else ""
    if ref["kind"] == "block":
        n = next(i for i, b in enumerate(art["content"]["blocks"], 1) if b.get("id") == ref["block"])
        return f"el bloque [{n}]" + (f": «{snippet}»" if snippet else "")
    if ref["kind"] == "slide_field":
        return f"la diapositiva [{ref['slide'] + 1}]" + (f": «{snippet}»" if snippet else "")
    return "la celda o rango " + (f"{ref['sheet']}!" if ref.get("sheet") else "") + ref["range"]


# ── datos ──
def probe(root: Path, src: str, sheet: str | None):
    from app.agent.data_sql import run_query
    from app.execution.tools import ToolError

    def probar(sql: str) -> dict:
        try:
            return run_query(root, src, sql, sheet)
        except ToolError as exc:
            raise ValueError(str(exc)) from exc
    return probar


async def _abrir(job: Job, root: Path, src: str, sheet: str | None = None) -> bool:
    probar = probe(root, src, sheet)
    try:
        job.extra["sample"] = await asyncio.to_thread(probar, "SELECT * FROM data LIMIT 8")
    except ValueError:
        return False
    job.extra["probe"] = probar
    return True


async def _fuente(job: Job, files: list[dict], tmp: Path, call, phase) -> tuple[str, str, list[dict]]:
    """Deja en `job.extra` la muestra y el ejecutor de consultas. → (origen del panel, CSV nuevo que habrá que guardar, avisos)."""
    from app.core.workspace import get_workspace_root
    root, src = get_workspace_root(), str(job.content.get("source") or "")
    if src.startswith("mcp:"):
        raise GenError("mcp_source")
    adjunto = next((f for f in files if f["name"].lower().endswith((".csv", ".tsv", ".json", ".jsonl"))), None)
    if adjunto:
        nombre = re.sub(r"[^\w.-]+", "_", Path(adjunto["name"].replace("\\", "/")).name).strip("._")[-80:] or "datos.csv"
        (tmp / nombre).write_text(adjunto["text"], encoding="utf-8")
        if not await _abrir(job, tmp, nombre):
            raise GenError("bad_source", adjunto["name"])
        return nombre, adjunto["text"], []
    citado = next((m for m in _ARCHIVO.findall(job.ask) if (root / m).is_file()), "") if ".." not in job.ask else ""
    for cand in (citado, src):
        if cand and await _abrir(job, root, cand, job.content.get("sheet") if cand == src else None):
            return cand, "", []
    if job.mode == "edit":
        raise GenError("bad_source", src)
    nombre, texto, inventado = await gen.ask_model(job, grid.dataset_prompt, lambda _j, t, _c: grid.dataset_csv(t), call, phase)
    (tmp / f"{nombre}.csv").write_text(texto, encoding="utf-8")
    if not await _abrir(job, tmp, f"{nombre}.csv"):
        raise GenError("no_result", "la tabla generada no se pudo leer")
    return f"{nombre}.csv", texto, [{"code": "sample_data"}] if inventado else []


def _guardar_datos(nombre: str, texto: str) -> str:
    """Escribe el CSV en `datos/` del espacio de trabajo, confinado y sin pisar nunca un archivo que ya exista."""
    from app.core.workspace import Workspace, WorkspaceError
    ws, base = Workspace(), Path(nombre)
    for n in range(1, 60):
        ruta = f"datos/{base.stem}{f'_{n}' if n > 1 else ''}{base.suffix}"
        if ws.exists(ruta):
            if ws.read(ruta) == texto:                            # los mismos datos otra vez: se reutiliza
                return ruta
            continue
        try:
            return ws.write(ruta, texto, overwrite=False, to_utf8=True).path
        except WorkspaceError as exc:
            if "ya existe" not in str(exc):
                raise GenError("bad_source", str(exc)) from exc
    raise GenError("bad_source", nombre)


# ── petición ──
def _save(store, art: dict, content: dict, title: str, actor: str = "agent") -> dict:
    from app.artifacts import contract
    ops = gen.diff_ops(art["content"], content)
    contract.dry_run(art["type"], art["content"], ops)                   # si no se puede guardar, ni siquiera cambia el título
    base = art["revision"]
    if title and title != art["title"]:                                   # antes que el contenido: «deshacer» quita lo generado, no el nombre
        base = store.set_title(art["id"], title, actor=actor)["revision"]
        if base != art["revision"] + 1:
            base = art["revision"]
    return store.patch(art["id"], base, ops, actor=actor)


def apply_sample(store, art: dict, sid: str, lang: str, rename: bool = False) -> dict:
    """Pone una muestra en el artefacto, en una sola revisión que se puede deshacer. ValueError si no existe."""
    from app.artifacts import samples
    m = samples.get(art["type"], sid, lang)
    if m["csv"]:
        m["content"]["source"] = _guardar_datos(Path(m["content"]["source"]).name, m["csv"])
    return _save(store, art, m["content"], m["title"] if rename else "", "user") if m["content"] != art["content"] else art


_AMBITO = {"docs": "env:docs", "slides": "env:slides", "sheet": "env:sheets", "design": "env:canva", "whiteboard": "env:board", "data": "env:data", "page": "env:code"}


def skill_for(registry, kind: str, ask: str, excluded=frozenset(), *, max_tokens: int = 1200) -> str:
    """Las instrucciones de la skill de ESTE entorno que encaja con lo pedido, o de la que se nombre («/nombre»), aunque sea global. Una global no entra por parecido: están
    escritas para la conversación («resumen de documento» se colaba al pedir un artículo). '' si no hay ninguna o si necesita herramientas, que aquí el modelo no tiene."""
    from app.skills.router import route
    if registry is None or not registry.skills:
        return ""
    d = route(registry, ask, scope=_AMBITO[kind], excluded=excluded, max_skills=1, max_tokens=max_tokens)
    sk = registry.get(d.selected[0].id) if d.selected else None
    if sk is None or (sk.scope == "global" and d.selected[0].reason != "explicit") or sk.required_tools or sk.allowed_tools or sk.has_scripts or not sk.body.strip():
        return ""
    return f"Pautas de la skill «{sk.name}» para el contenido y el estilo (el formato de la respuesta es el que se pide aquí):\n" + gen.base.clip(sk.body, max_tokens * 4)


async def _fuentes(job: Job, files: list[dict], blobs: list[tuple[str, bytes]], strict: bool):
    """Lee los archivos, deja en el encargo solo las partes que tienen que ver con lo que se pide y, en modo estricto, devuelve con qué comprobar las citas."""
    todo = [*blobs, *((f["name"] if f["name"].lower().endswith(grounded.F.TEXT) else f["name"] + ".txt", f["text"].encode("utf-8")) for f in files)] if strict else blobs
    if strict:
        job.context = ""
        if not todo:
            raise GenError("no_sources")

    def lee():
        trozos = grounded.read(todo)
        with tempfile.TemporaryDirectory(prefix="andromeda-src-") as d:
            return trozos, grounded.compute(todo, trozos, Path(d)) if strict else []
    trozos, calculado = await asyncio.to_thread(lee)
    return grounded.prepare(job, trozos, calculado, strict)


async def _build(job: Job, call, phase, emit):
    """Lo nuevo, por partes; si el plan no sale (un modelo muy pequeño), la petición única de siempre: algo corto es mejor que nada."""
    if deep.applies(job):
        try:
            return await deep.build(job, call, phase, emit)
        except GenError as exc:
            if exc.code != "no_result":
                raise
    return await gen.generate(job, call, phase)


async def _run(store, art: dict, body: dict, run: Callable[..., Awaitable[dict]], limit: int, emit: Callable[[dict], None], see=None) -> dict:
    from app.artifacts import gate
    kind, ask = art["type"], body["ask"]
    files = body["files"]
    job = Job(kind, "answer", ask, art["content"], art["title"], history=body["history"], selection=body["selection"], limit=limit,
              context=clip("\n\n".join(f"--- {f['name']} ---\n{f['text']}" for f in files), gen.CONTEXT_MAX))

    async def call(msgs: list[dict], tokens: int, schema: dict | None, temperature: float) -> dict:
        return await run(msgs, tokens, fmt=schema, temperature=temperature, on_delta=lambda t: emit({"type": "delta", "n": len(t)}))
    if not files and (borrado := await asyncio.to_thread(erase.resolve, kind, ask, art["content"], body["ref"])):      # se entiende sin modelo: al instante y sin tocar nada más
        emit({"type": "phase", "phase": "applying", "attempt": 1, "mode": "edit"})
        contenido, sello = await gate.run(store, art, borrado.content, call=None, ask=ask, limit=limit, emit=emit, rounds=0)
        nuevo = await asyncio.to_thread(_save, store, art, contenido, "")
        return {"type": "done", "changed": True, "mode": "edit", "revision": nuevo["revision"], "title": nuevo["title"], "counts": borrado.counts, "notes": [], "check": sello}
    blobs = body.get("blobs") or []
    if not files and not blobs and (global_ := whole.detect(job)):
        job.mode = "edit"

        def paso(p: str, n: int) -> None:
            emit({"type": "phase", "phase": p, "attempt": n, "mode": "edit"})
        paso("reading", 1)
        built = await whole.run(job, global_, call, paso, emit)
        _, sello = await gate.run(store, art, built.content, call=None, ask=ask, limit=limit, emit=emit, rounds=0)      # la estructura es la misma: se mide, no se rehace
        paso("saving", 1)
        nuevo = await asyncio.to_thread(_save, store, art, built.content, "")
        return {"type": "done", "changed": True, "mode": "edit", "revision": nuevo["revision"], "title": nuevo["title"], "counts": built.counts, "notes": built.notes, "check": sello}
    fuentes = None
    if blobs or body.get("grounded"):
        fuentes = await _fuentes(job, files, blobs, body.get("grounded") and kind in grounded.KINDS)
    if not files and not blobs and gen.intent(kind, ask) == "answer":
        emit({"type": "phase", "phase": "answering", "attempt": 1})
        r = await run(gen.answer_messages(job), 900, fmt=None, temperature=0.3, on_delta=lambda t: emit({"type": "text", "text": t}))
        return {"type": "done", "changed": False, "text": r["text"], "revision": art["revision"]}
    job.mode, extra = gen.plan(kind, ask, art["content"])
    job.extra |= extra
    guia = await asyncio.to_thread(design_guide.load, store, art)
    if guia:
        job.extra["guide"] = guia
        job.extra["rule"] = "\n\n".join(x for x in (job.extra.get("rule"), design_guide.G.prompt(guia)) if x)
    if body.get("skill"):
        job.extra["skill"] = body["skill"]
    emit({"type": "phase", "phase": "reading", "attempt": 1, "mode": job.mode})

    def phase(p: str, n: int) -> None:
        emit({"type": "phase", "phase": p, "attempt": n, "mode": job.mode})
    notas: list[dict] = []
    if kind == "data":
        with tempfile.TemporaryDirectory(prefix="andromeda-gen-") as d:
            src, texto, notas = await _fuente(job, files, Path(d), call, phase)
            if src != art["content"].get("source"):
                job.content = {k: v for k, v in art["content"].items() if k != "sheet"} | {"source": f"datos/{src}" if texto else src}
            built = await gen.generate(job, call, phase)
        if texto:
            built.content["source"] = await asyncio.to_thread(_guardar_datos, src, texto)
            notas.append({"code": "data_file", "detail": built.content["source"]})
    else:
        built = await _build(job, call, phase, emit)
    creada = job.mode == "create" and not job.extra.get("append")
    if fuentes:
        phase("citing", 1)
        quitado = await grounded.enforce(job, built, fuentes, call)
    if guia:
        built.content, n = await asyncio.to_thread(design_guide.after, kind, built.content, guia, created=creada, ask=ask)
        if n:
            notas.append({"code": "design_fixed", "n": n})
    built.content, sello = await gate.run(store, art, built.content, call=call, see=see if creada else None, ask=ask, created=creada, limit=limit, emit=emit)
    if fuentes:                                                                # la revisión visual puede haber reescrito algo: las citas son lo último que se comprueba
        final = await grounded.enforce(job, built, fuentes)
        final.dropped = quitado.dropped + final.dropped
        notas += grounded.notes(final)
        built.content = _kinds.get(kind).validate(built.content)
    phase("saving", 1)
    nuevo = await asyncio.to_thread(_save, store, art, built.content, built.title if body["rename"] else "")
    return {"type": "done", "changed": True, "mode": job.mode, "revision": nuevo["revision"], "title": nuevo["title"], "counts": built.counts, "notes": [*notas, *built.notes], "check": sello}


def parse_body(art: dict, b: dict) -> dict:
    """Valida la petición. ValueError con el motivo."""
    from app.artifacts import selection as _sel
    ask = b.get("ask").strip() if isinstance(b.get("ask"), str) else ""
    if not ask or len(ask) > gen.ASK_MAX:
        raise ValueError(f"escribe qué quieres (1–{gen.ASK_MAX} caracteres)")
    files = [{"name": str(f.get("name") or "archivo")[:200], "text": f["text"]} for f in (b.get("files") if isinstance(b.get("files"), list) else [])[:20]
             if isinstance(f, dict) and isinstance(f.get("text"), str) and f["text"].strip()]
    if sum(len(f["text"]) for f in files) > gen.CONTEXT_MAX:
        raise ValueError(f"los archivos superan {gen.CONTEXT_MAX} caracteres")
    blobs = []
    for f in (b.get("files") if isinstance(b.get("files"), list) else [])[:20]:
        if isinstance(f, dict) and isinstance(f.get("data"), str) and f["data"]:
            try:
                blobs.append((str(f.get("name") or "archivo")[:200], base64.b64decode(f["data"].split(",", 1)[-1], validate=True)))
            except ValueError as exc:
                raise ValueError("un archivo adjunto no se pudo leer") from exc
    if sum(len(x) for _, x in blobs) > grounded.F.MAX_FILE:
        raise ValueError(f"los archivos superan {grounded.F.MAX_FILE // 1024 // 1024} MB")
    ref = None
    if isinstance(b.get("target"), dict):
        try:
            ref = _sel.parse_ref(art, {**b["target"], "base_revision": art["revision"]})
        except ValueError:
            ref = None                                                   # la selección ya no existe: se trabaja sobre el conjunto
    snippet = b.get("selection") if isinstance(b.get("selection"), str) else ""
    return {"ask": ask, "files": files, "blobs": blobs, "grounded": b.get("grounded") is True or b.get("source_grounded_only") is True, "rename": b.get("rename") is True, "ref": ref or _viendo(art, b.get("view")), "selection": describe_selection(art, ref, snippet),
            "history": [one_line(x, 300) for x in (b.get("history") if isinstance(b.get("history"), list) else [])[-4:] if isinstance(x, str) and x.strip()]}


def _viendo(art: dict, n) -> dict | None:
    """La diapositiva que se ve en pantalla, cuando no hay nada seleccionado. Solo la usa el borrado directo: al modelo no se le dice que está marcada."""
    ok = art["type"] == "slides" and isinstance(n, int) and not isinstance(n, bool) and 0 <= n < len(art["content"]["slides"])
    return {"kind": "slide_field", "slide": n, "field": ""} if ok else None


async def stream(store, art: dict, body: dict, run: Callable[..., Awaitable[dict]], limit: int, explain: Callable[[Exception], str], see=None) -> AsyncIterator[dict]:
    """Eventos: phase, delta (caracteres), artifact.section_ready (una parte terminada, para verla), artifact.verified (el sello de la revisión), text (respuesta a una pregunta) y, al final, uno solo de done | error. Cerrar el iterador cancela."""
    aid = art["id"]
    if aid in _active:
        yield {"type": "error", "code": "busy", "detail": ""}
        return
    _active.add(aid)
    cola: asyncio.Queue = asyncio.Queue()

    async def trabajo() -> None:
        try:
            cola.put_nowait(await _run(store, art, body, run, limit, cola.put_nowait, see))
        except GenError as exc:
            cola.put_nowait({"type": "error", "code": exc.code, "detail": str(exc)[:400] if str(exc) != exc.code else ""})
        except Conflict:
            cola.put_nowait({"type": "error", "code": "conflict", "detail": ""})
        except (ArtifactError, ValueError) as exc:
            cola.put_nowait({"type": "error", "code": "no_result", "detail": str(exc)[:400]})
        except Exception as exc:                                         # noqa: BLE001 — motor parado, modelo que no carga…: un aviso, no un flujo cortado
            cola.put_nowait({"type": "error", "code": "model", "detail": explain(exc)})
    tarea = asyncio.create_task(trabajo())
    try:
        while True:
            ev = await cola.get()
            yield ev
            if ev["type"] in ("done", "error"):
                return
    finally:
        _active.discard(aid)
        if not tarea.done():
            tarea.cancel()
