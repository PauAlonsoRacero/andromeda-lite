"""visual.py — cómo se ve un artefacto: cada sección como imagen, lo que se puede medir en ella y la diferencia con una revisión anterior.

Todo es medición (contraste, textos que se salen o se pisan, notas tapadas, fórmulas rotas, desbordes por ancho de pantalla): sale igual cada
vez y no necesita modelo. La opinión de un modelo de visión, si lo hay, la pide `control_plane.studio` y se suma a esto."""
from __future__ import annotations

import io

from app.artifacts import aci, kinds
from app.environments import blueprint as B
from app.vision import core
from app.vision import design_guard as G

PASS = 8.5                                               # nota a partir de la cual no se sigue retocando
MAX_PAGES = 40
VISIBLE = ("slides", "docs", "design", "whiteboard")     # tipos que el servidor sabe dibujar; los demás los dibuja la interfaz


def _slides(store, art: dict) -> list[dict]:
    from app.artifacts import slide_view
    from app.environments import scene
    try:
        escenas = slide_view.scenes(art["content"], store.folder(art["id"]) / "assets")
    except ValueError:                                   # falta una imagen: se mide el resto y se dice
        limpio = {**art["content"], "slides": [{k: v for k, v in s.items() if k not in ("image", "image_ref")} for s in art["content"]["slides"]]}
        escenas = slide_view.scenes(limpio)
    out = []
    for p, s, e in zip(aci._parts("slides", art["content"]), art["content"]["slides"], escenas, strict=True):      # noqa: SLF001
        fs = G.audit_board(e.board)
        n = sum(len(str(t).split()) for t in (s.get("title"), s.get("subtitle"), s.get("quote"), *(s.get("bullets") or []), *(s.get("left") or []), *(s.get("right") or [])) if t)
        if n > B.MAX_WORDS:
            fs.append(G.finding("too_much_text", p["id"], f"{n} palabras: en una diapositiva se leen bien {B.MAX_WORDS}", "warn", value=n))
        aire = 1 - scene.ink(e)
        if aire < B.MIN_WHITESPACE:
            fs.append(G.finding("crowded", p["id"], f"solo queda libre el {aire:.0%} (mínimo {B.MIN_WHITESPACE:.0%})", "warn", value=round(aire, 2)))
        if s["layout"] == "image" and not (s.get("image") or s.get("image_ref")):
            fs.append(G.finding("missing_image", p["id"], "la diapositiva espera una imagen y no la tiene", "warn"))
        out.append({"id": p["id"], "title": p["title"], "board": e.board, "findings": fs})
    return out


def _design(store, art: dict) -> list[dict]:
    return [{"id": p["id"], "title": p["title"], "board": p["value"] if "layers" in p["value"] else None, "findings": G.audit_board(p["value"]) if "layers" in p["value"] else []}
            for p in aci._parts("design", art["content"])]      # noqa: SLF001


def _docs(store, art: dict) -> list[dict]:
    """Por página: es lo que se imprime. Se mide la página ya compuesta, no el Markdown."""
    pdf, _, _ = kinds.get("docs").export(art, "pdf", store.folder(art["id"]))
    paginas = (core.pdf_pages(pdf) or [])[:MAX_PAGES]
    out = []
    for i, im in enumerate(paginas):
        fs = []
        cajas = [b for b in core.regions(im) if b["y"] < im.height * 0.9]                # sin el número de página
        if not cajas:
            fs.append(G.finding("blank_page", f"p{i + 1}", "página en blanco", "warn"))
        elif 0 < i == len(paginas) - 1 and max(b["y"] + b["h"] for b in cajas) < im.height * 0.16:
            fs.append(G.finding("short_page", f"p{i + 1}", "la última página lleva solo un par de líneas", "warn"))
        out.append({"id": f"p{i + 1}", "title": "", "image": im, "findings": fs})
    from app.environments.design_system import contrast_problems
    out = out or [{"id": "p1", "title": "", "findings": []}]                           # sin con qué dibujar el PDF se mide al menos el tema
    out[0]["findings"] += [G.finding("contrast", "theme", f"color del tema poco legible: {p}") for p in contrast_problems(aci.style_of(art).colors)[:3]]
    return out


def _whiteboard(store, art: dict) -> list[dict]:
    from app.artifacts.kinds import board as K
    from app.environments import board_layout
    c, fs = art["content"], []
    if not c["nodes"]:
        return []
    p = board_layout.problems(c)
    fs += [G.finding("overlap", a, "se pisa con otro elemento", other=b) for a, b in p["overlaps"][:12]]
    fs += [G.finding("arrow_over_note", e, "la flecha pasa por encima de una nota", "warn", other=n) for e, n in p["through"][:12]]
    if p["crossings"] > max(2, len(c["edges"]) // 3):
        fs.append(G.finding("crossings", "board", f"{p['crossings']} cruces de flechas", "warn", value=p["crossings"]))
    return [{"id": "board", "title": "", "png": lambda: K._png(c)[0], "findings": fs}]      # noqa: SLF001


def _sheet(store, art: dict) -> list[dict]:
    malas, ps = aci.formula_errors(art["content"]), aci._parts("sheet", art["content"])      # noqa: SLF001
    return [{"id": p["id"], "title": p["title"], "findings": [G.finding("formula_error", p["id"], m, text=m) for m in malas if len(ps) == 1 or m.startswith(f"«{p['id']}»!")][:20]} for p in ps]


def _data(store, art: dict) -> list[dict]:
    filas = {w["id"]: w for w in store.load_data_cache(art["id"]).get("widgets", [])}
    out = []
    for p in aci._parts("data", art["content"]):      # noqa: SLF001
        r, fs = filas.get(p["id"]), []
        if r is None or r.get("query") != p["value"]["sql"]:
            fs.append(G.finding("stale", p["id"], "sin calcular con la consulta actual", "warn"))
        elif r.get("error"):
            fs.append(G.finding("query_error", p["id"], r["error"], text=r["error"]))
        elif not r.get("rows"):
            fs.append(G.finding("no_rows", p["id"], "la consulta no devuelve filas", "warn"))
        out.append({"id": p["id"], "title": p["title"], "findings": fs})
    return out


def _page(store, art: dict) -> list[dict]:
    vistos, fs = set(), []
    for nombre, lista in G.audit_viewports(art["content"]["html"]).items():
        for f in lista:
            if (f["rule"], f["where"]) not in vistos:                               # el mismo ancho fijo falla en el móvil y en la tableta: se cuenta una vez
                vistos.add((f["rule"], f["where"]))
                fs.append({**f, "device": nombre})
    return [{"id": "page", "title": "", "findings": fs[:20]}]


_VIEW = {"slides": _slides, "design": _design, "docs": _docs, "whiteboard": _whiteboard, "sheet": _sheet, "data": _data, "page": _page}


def views(store, art: dict) -> list[dict]:
    try:
        return _VIEW[art["type"]](store, art)
    except core.VisionError as exc:
        raise aci.AciError(str(exc)) from exc


def image(view: dict, side: int = 1280):
    """La sección dibujada, o None si este tipo lo dibuja la interfaz."""
    from PIL import Image
    if view.get("image") is not None:
        im = view["image"]
    elif view.get("board"):
        from app.environments.layers import render_png
        b = view["board"]
        im = Image.open(io.BytesIO(render_png(b, min(2.0, side / max(b["width"], b["height"])))))
    elif view.get("png"):
        im = Image.open(io.BytesIO(view["png"]()))
    else:
        return None
    im = im.convert("RGB")
    if max(im.size) > side:
        im.thumbnail((side, side), Image.LANCZOS)
    return im


def at(store, aid: str, revision: int | None) -> dict:
    art = store.get(aid)
    if revision is None or revision == art["revision"]:
        return art
    return {**art, "content": store.revision_content(aid, int(revision)), "revision": int(revision)}


def one(vs: list[dict], section_id: str | None) -> dict:
    v = vs[0] if vs and section_id is None else next((v for v in vs if v["id"] == section_id), None)
    if v is None:
        raise aci.AciError(f"la sección «{str(section_id)[:40]}» no existe (hay: {', '.join(v['id'] for v in vs[:20])})" if vs else "no hay nada que comprobar todavía")
    return v


def summary(art: dict, vs: list[dict], section_id: str | None = None) -> dict:
    if section_id is not None:
        vs = [one(vs, section_id)]
    secs = [{"id": v["id"], "title": v["title"], "score": G.score(v["findings"]), "findings": v["findings"]} for v in vs]
    peor = min((s["score"] for s in secs), default=10.0)
    media = sum(s["score"] for s in secs) / len(secs) if secs else 10.0
    nota = round((peor + media) / 2, 1)                   # una sección rota no se diluye entre veinte buenas
    return {"id": art["id"], "type": art["type"], "revision": art["revision"], "score": nota, "ok": nota >= PASS and not any(f["severity"] == "error" for s in secs for f in s["findings"]),
            "pass": PASS, "image": art["type"] in VISIBLE, "sections": secs}


def check(store, aid: str, section_id: str | None = None, *, revision: int | None = None) -> dict:
    art = at(store, aid, revision)
    return summary(art, views(store, art), section_id)


def render(store, aid: str, section_id: str | None = None, *, revision: int | None = None, marks: bool = False, side: int = 1280) -> dict:
    """{png, marks?}: la sección como imagen; con `marks`, cada elemento numerado y el JSON que dice qué es cada número."""
    art = at(store, aid, revision)
    v = one(views(store, art), section_id)
    im = image(v, side)
    if im is None:
        raise aci.AciError("este tipo lo dibuja la interfaz: no hay imagen en el servidor")
    if not marks:
        return {"png": core.png(im), "size": [im.width, im.height]}
    cajas = None
    if v.get("board"):
        k = im.width / v["board"]["width"]
        cajas = [{**b, **{x: b[x] * k for x in ("x", "y", "w", "h")}} for b in core.board_boxes(v["board"])]
    m = core.detect_and_mark(im, cajas)
    return {"png": core.png(m["image"]), "size": m["size"], "marks": m["marks"], "method": m["method"]}


def diff(store, aid: str, section_id: str | None, base: int, *, revision: int | None = None, side: int = 1280) -> dict:
    """Qué ha cambiado a la vista desde la revisión `base`."""
    a, b = at(store, aid, base), at(store, aid, revision)
    vb = one(views(store, b), section_id)
    va = next((v for v in views(store, a) if v["id"] == vb["id"]), None)
    ib, ia = image(vb, side), image(va, side) if va else None
    if ib is None:
        raise aci.AciError("este tipo lo dibuja la interfaz: no hay imagen en el servidor")
    if ia is None:
        return {"new": True, "size": ib.size, "ssim": 0.0, "changed": 1.0, "boxes": [], "png": core.png(ib), "base": base, "revision": b["revision"]}
    d = core.visual_diff(ia, ib)
    return {"new": False, "size": ib.size, **{k: d[k] for k in ("ssim", "changed", "boxes", "same_size")}, "png": core.png(d["image"]), "base": base, "revision": b["revision"]}
