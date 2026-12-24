"""studio_panel.py — el panel «Crear» de un entorno: junta el contenido abierto con el motor (`environments/studio_panel`), las voces y el almacén.

El resumen hablado se guarda en la carpeta del artefacto (`briefing.json` y `briefing.wav`) y se va con él; lo demás nace como un artefacto nuevo del
mismo proyecto, con su origen anotado, y lo abierto no cambia. Nada pasa por herramientas ni por la red."""
from __future__ import annotations

import asyncio
import base64
import json
import re
from collections.abc import AsyncIterator, Callable
from functools import partial
from pathlib import Path

from app.artifacts import aci, assemble, gen
from app.artifacts.gen import base, board
from app.artifacts.gen.base import GenError, Job
from app.artifacts.store import ArtifactError
from app.control_plane.studio import _ask
from app.platform_support.fsutil import atomic_write_json
from app.environments import blueprint as B
from app.environments import design_system as D
from app.environments import file_slicer as F
from app.environments import studio_panel as P
from app.media import duo
from app.vision import core

ACTIONS = ("audio", "interactive", "sketch")
MIN_TEXT = 200
_JSON, _WAV = "briefing.json", "briefing.wav"
_WORDS = {"es": "el la de que y en los las una por con para del", "en": "the of and to in is for that with are this", "ca": "el la de que i en els les una per amb dels és", "de": "der die das und ist für mit den ein nicht auf",
          "fr": "le la les des et est pour une dans avec que du"}


def lang_of(text: str, fallback: str) -> str:
    """El idioma del material: con él se habla y se escribe, esté como esté la interfaz."""
    if len(re.findall(r"[\u4e00-\u9fff]", text)) > len(text) * 0.15:
        return "zh"
    ws = re.findall(r"[^\W\d_]+", text[:20_000].lower())
    n = {k: sum(w in v for w in ws) for k, v in ((k, set(v.split())) for k, v in _WORDS.items())}
    mejor = max(n, key=lambda k: n[k])
    return mejor if n[mejor] >= 4 else fallback if fallback in D_LANGS else "es"


D_LANGS = ("es", "en", "ca", "de", "fr", "zh")


# ── qué hay en lo que está abierto ───────────────────────────────────────────────────────────
def _table(name: str, rows: list[list]) -> dict | None:
    """Una tabla de verdad: la primera fila con al menos dos títulos de texto y, debajo, datos."""
    rows = [list(r) for r in rows]
    while rows and sum(v not in (None, "") for v in rows[0]) < 2:
        rows.pop(0)
    if len(rows) < 3:
        return None
    ancho = max((j + 1 for j, v in enumerate(rows[0]) if v not in (None, "")), default=0)
    cab = [str(v if v not in (None, "") else f"{F.col(j)}") for j, v in enumerate(rows[0][:ancho])]
    datos: list[list] = []
    for r in rows[1:]:
        r = (r + [None] * ancho)[:ancho]
        if all(v in (None, "") for v in r):
            break                                                        # lo de después de un hueco es otra cosa (notas, un total aparte)
        datos.append(r)
    if len(datos) < 2 or not all(isinstance(v, str) for v in rows[0][:ancho] if v not in (None, "")):
        return None
    if re.fullmatch(r"\s*(?:sub)?totale?s?\b.*|\s*(?:gesamt|summe|suma|sum|合计|总计)\s*", str(datos[-1][0] or ""), re.I) and len(datos) > 2:
        datos.pop()                                                      # la fila del total se sumaría dos veces
    return {"name": name, "header": cab, "rows": datos}


def _cells(text: str):
    t = text.strip().replace("\u202f", "").replace("\u00a0", "")
    m = re.fullmatch(r"([-−]?\d[\d.,]*)\s*(?:€|\$|£|%)?", t)
    if not m:
        return text
    vs = P.numbers(m.group(1))
    return next(iter(vs[0][1])) if vs and len(vs[0][1]) == 1 else text


def source(store, art: dict, files: list[tuple[str, bytes]]) -> tuple[str, list[dict]]:
    """(texto, tablas) de lo que está abierto y de los archivos que se adjuntan."""
    k, c = art["type"], art["content"]
    texto: list[str] = []
    tablas: list[dict | None] = []
    vacio = gen.is_blank(k, c)
    if not vacio and k == "docs":
        from app.artifacts.kinds.docs import to_markdown
        texto.append(to_markdown(c))
        tablas += [_table("", [b.get("header") or [], *([_cells(v) if isinstance(v, str) else v for v in r] for r in b.get("rows") or [])]) for b in c["blocks"] if b["type"] == "table"]
    elif not vacio and k == "slides":
        from app.artifacts.export_map import slide_texts
        texto += ["\n".join([*slide_texts(s, True), str(s.get("notes") or "")]).strip() for s in c["slides"]]
    elif not vacio and k == "sheet":
        from app.artifacts import sheet_engine as E
        for s in E.evaluate_book(c)["sheets"]:
            rows = s["values"]
            tablas.append(_table(s["name"], rows))
            texto.append(f"# {s['name']}\n" + "\n".join(" | ".join("" if v is None else str(v) for v in r) for r in rows if any(v not in (None, "") for v in r)))
    elif not vacio and k == "data":
        for w in (store.load_data_cache(art["id"]) or {}).get("widgets", []):
            if w.get("rows"):
                tablas.append(_table(w.get("title") or "", [w["columns"], *w["rows"]]))
                texto.append(f"# {w.get('title', '')}\n" + "\n".join(" | ".join("" if v is None else str(v) for v in r) for r in [w["columns"], *w["rows"][:60]]))
    elif not vacio and k == "page":
        texto.append(re.sub(r"\s*\n\s*", "\n", re.sub(r"<[^>]+>", "\n", re.sub(r"<(script|style)\b.*?</\1>", "", c["html"], flags=re.S | re.I))).strip())
    elif not vacio:
        texto += [f"{p['title']}\n" + "\n".join(t for t in _strings(p["value"]) if t) for p in aci._parts(k, c)]             # noqa: SLF001
    for name, data in files:
        trozos = F.read(name, data)
        texto.append(F.render(trozos))
        hojas: dict[str, dict[tuple[int, int], object]] = {}
        for s in trozos:
            for a, v in s.cells.items():
                m = re.fullmatch(r"([A-Z]+)(\d+)", a)
                if m:
                    hojas.setdefault(s.sheet or s.file, {})[int(m.group(2)) - 1, F._num_col(m.group(1))] = v                 # noqa: SLF001
        for h, cs in hojas.items():
            x0, w, n = min(j for _, j in cs), max(j for _, j in cs), max(i for i, _ in cs)
            tablas.append(_table(h, [[cs.get((i, j)) for j in range(x0, w + 1)] for i in range(min(i for i, _ in cs), min(n, 5000) + 1)]))
    return "\n\n".join(t for t in texto if t.strip()), [t for t in tablas if t]


def _strings(v) -> list[str]:
    if isinstance(v, dict):
        return [str(v[k]) for k in ("text", "label") if isinstance(v.get(k), str)] + [t for k in ("layers",) for t in _strings(v.get(k))]
    return [t for x in v for t in _strings(x)] if isinstance(v, list) else []


# ── resumen hablado guardado ─────────────────────────────────────────────────────────────────
def briefing(store, aid: str) -> dict | None:
    art = store.get(aid)
    d: Path = store.folder(aid)
    try:
        b = json.loads((d / _JSON).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return {**b, "audio": (d / _WAV).is_file(), "stale": b.get("revision") != art["revision"]}


def briefing_audio(store, aid: str) -> bytes:
    store.get(aid)
    try:
        return (store.folder(aid) / _WAV).read_bytes()
    except OSError as exc:
        raise ArtifactError("este resumen no tiene audio") from exc


def forget_briefing(store, aid: str) -> None:
    store.get(aid)
    for n in (_JSON, _WAV):
        (store.folder(aid) / n).unlink(missing_ok=True)


def _keep(store, art: dict, b: P.Briefing, engine: str) -> dict:
    d: Path = store.folder(art["id"])
    if b.wav:
        tmp = d / (_WAV + ".tmp")
        tmp.write_bytes(b.wav)
        tmp.replace(d / _WAV)
    else:
        (d / _WAV).unlink(missing_ok=True)
    fila = {"title": b.title, "lang": b.lang, "turns": b.turns, "starts": b.starts, "seconds": b.seconds, "engine": engine, "revision": art["revision"]}
    atomic_write_json(d / _JSON, fila, ensure_ascii=False)
    return {**fila, "audio": bool(b.wav), "stale": False}


# ── cada acción ──────────────────────────────────────────────────────────────────────────────
def _new(store, art: dict, kind: str, title: str, content: dict, how: str) -> dict:
    nuevo = store.create(kind, title or art["title"], content, actor="agent", project_id=art.get("project_id"))
    return {"id": nuevo["id"], "type": kind, "title": nuevo["title"], "how": how}


async def _audio(store, art: dict, body: dict, ask, texto: str, lang: str, voces, emit) -> dict:
    hay = await asyncio.to_thread(voces, lang)
    di, motor = hay if hay else (None, "")
    b = await P.generate_audio_briefing(ask, texto, lang=lang, minutes=base.integer(body.get("minutes")) or 3, focus=str(body.get("focus") or "")[:2000], speak=di, join=duo.join if di else None,
                                        progress=lambda fase, i, n: emit({"type": "phase", "phase": fase, "n": i, "total": n}))
    notas = ([] if di else [{"code": "no_voice"}]) + ([{"code": "dropped", "n": b.dropped}] if b.dropped else [])
    return {"briefing": await asyncio.to_thread(_keep, store, art, b, motor), "notes": notas}


async def _interactive(store, art: dict, body: dict, ask, texto: str, tablas: list[dict], lang: str, limite: int) -> dict:
    k = str(body.get("kind") or "")
    st = aci.style_of(art)
    p = await P.generate_interactive_artifact(ask, k, base.clip(texto, limite), st, lang=lang, focus=str(body.get("focus") or "")[:2000], tables=tablas, name=art["title"])
    notas = [{"code": c, "n": n} for c, n in (("dropped", p.dropped), ("assumed", p.assumed)) if n]
    return {"artifact": await asyncio.to_thread(_new, store, art, "page", p.title, {"html": p.html}, k), "counts": p.counts, "notes": notas}


def _photo(data: bytes) -> tuple[str, int]:
    """La foto derecha, a un tamaño que un modelo de visión lee bien, y cuántas zonas dibujadas tiene."""
    im = core.load(data).convert("RGB")
    im.thumbnail((core.SIDE, core.SIDE))
    return base64.b64encode(core.png(im)).decode(), len(core.regions(im))


async def _sketch(store, art: dict, body: dict, see, image: bytes, lang: str) -> dict:
    foto, zonas = await asyncio.to_thread(_photo, image)
    st = aci.style_of(art)
    s = await P.sketch_to_artifact(see, foto, st, target=str(body.get("target") or "auto"), lang=lang, blocks=zonas)
    if s.kind == "app":
        kind, contenido = "page", s.data
    elif s.kind == "slide":
        kind = "slides"
        if "layout_id" in s.data:
            bp = B.parse({"env_type": "slides", "title": s.title, "lang": lang, "sections": [s.data]})
            contenido = assemble.build(bp, st)
        else:
            contenido = {"title": s.title, "lang": lang, "theme": {**D.to_content(st), "master": "plain"}, "slides": [s.data]}
    else:
        kind = "whiteboard"
        vacia = {"nodes": [], "edges": [], "groups": []}
        contenido = board.build(Job("whiteboard", "create", "", vacia), json.dumps(s.data), False).content
    return {"artifact": await asyncio.to_thread(_new, store, art, kind, s.title, contenido, "sketch"), "counts": {}, "notes": []}


async def run(store, art: dict, body: dict, *, call=None, see=None, files: list[tuple[str, bytes]] | None = None, image: bytes = b"", limit: int = 24_000,
              voices: Callable[[str], tuple | None] = lambda _l: None, explain: Callable[[Exception], str] = str) -> AsyncIterator[dict]:
    """Eventos `phase` y, al final, uno solo de done | error. Cerrar el iterador cancela el trabajo."""
    cola: asyncio.Queue = asyncio.Queue()

    async def trabajo() -> dict:
        accion = body.get("action")
        pedido = str(body.get("lang") or "")[:2]
        if accion == "sketch":
            cola.put_nowait({"type": "phase", "phase": "look"})
            return await _sketch(store, art, body, partial(_ask, see), image, pedido if pedido in D_LANGS else "es")
        cola.put_nowait({"type": "phase", "phase": "read"})
        try:
            texto, tablas = await asyncio.to_thread(source, store, art, files or [])
        except F.SliceError as exc:
            raise GenError("bad_file", str(exc)) from exc
        foco = str(body.get("focus") or "").strip()
        minimo = 0 if accion == "interactive" and body.get("kind") == "calculator" and foco else MIN_TEXT
        if len(texto) < minimo and not (tablas and accion == "interactive"):
            raise GenError("no_text")
        lang = lang_of(texto or foco, pedido)
        cola.put_nowait({"type": "phase", "phase": "write"})
        ask = partial(_ask, call)
        if accion == "audio":
            return await _audio(store, art, body, ask, base.clip(texto, limit), lang, voices, cola.put_nowait)
        return await _interactive(store, art, body, ask, texto, tablas, lang, limit)

    async def cierra() -> None:
        try:
            cola.put_nowait({"type": "done", **await trabajo()})
        except GenError as exc:
            cola.put_nowait({"type": "error", "code": exc.code, "detail": str(exc)[:300] if str(exc) != exc.code else ""})
        except duo.DuoError as exc:
            cola.put_nowait({"type": "error", "code": "voice", "detail": str(exc)[:300]})
        except (ArtifactError, ValueError) as exc:
            cola.put_nowait({"type": "error", "code": "no_result", "detail": str(exc)[:300]})
        except Exception as exc:                                                      # noqa: BLE001 — motor parado: un aviso, no un flujo cortado
            cola.put_nowait({"type": "error", "code": "model", "detail": explain(exc)[:300]})
    t = asyncio.create_task(cierra())
    try:
        while True:
            ev = await cola.get()
            yield ev
            if ev["type"] in ("done", "error"):
                return
    finally:
        t.cancel()
