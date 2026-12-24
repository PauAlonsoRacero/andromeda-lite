"""assemble.py — Blueprint → contenido de cada tipo de artefacto, sección a sección, y vuelta.

`build(bp, estilo)` monta el contenido completo; `slide_of`, `blocks_of`, `sheet_of`, `board_of`… montan UNA sección y son las mismas que usa
`aci.patch_section`: crear y editar pasan por el mismo sitio. No guarda nada ni llama al modelo."""
from __future__ import annotations

import hashlib
from html import escape

from app.environments import board_layout
from app.environments import scene as _scene
from app.environments.blueprint import Blueprint, Section
from app.environments.design_system import Style, css_tokens, to_content
from app.environments.layers import PRESETS, SIZES, svg_from_board

T = {   # rótulos que la maquetación necesita y el contenido no trae
    "es": ("Indicador", "Valor", "Variación", "Fecha", "Hito", "Detalle", "Fuente", "Resumen", "Categoría"),
    "ca": ("Indicador", "Valor", "Variació", "Data", "Fita", "Detall", "Font", "Resum", "Categoria"),
    "en": ("Metric", "Value", "Change", "Date", "Milestone", "Detail", "Source", "Summary", "Category"),
    "de": ("Kennzahl", "Wert", "Veränderung", "Datum", "Meilenstein", "Detail", "Quelle", "Überblick", "Kategorie"),
    "fr": ("Indicateur", "Valeur", "Variation", "Date", "Étape", "Détail", "Source", "Résumé", "Catégorie"),
    "zh": ("指标", "数值", "变化", "日期", "里程碑", "说明", "来源", "摘要", "类别")}


def words(lang: str) -> tuple[str, ...]:
    return T.get(lang, T["en"])


# ── presentaciones ──
TO_SLIDE = {"hero": "title", "split_50_50": "two_columns", "kpi_3col": "kpi", "comparison_table": "table", "timeline": "timeline", "data_story": "chart", "quote_full": "quote", "cards": "cards", "agenda": "agenda"}
TO_SECTION = {v: k for k, v in TO_SLIDE.items()} | {"section": "hero", "bullets": "bullets", "image": "image"}


def slide_of(s: Section) -> dict:
    d = s.model_dump(exclude_defaults=True)
    out: dict = {"id": s.id, "layout": TO_SLIDE[s.layout_id], "title": s.title or s.author or "·"}
    copia = {"hero": ("subtitle",), "split_50_50": ("left_title", "left", "right_title", "right"), "kpi_3col": ("kpis",), "cards": ("cards",), "agenda": (), "comparison_table": ("table",), "timeline": ("steps",), "data_story": ("chart",), "quote_full": ("quote", "author")}
    for k in (*copia[s.layout_id], "source", "notes"):
        if d.get(k):
            out[k] = d[k]
    if s.layout_id == "data_story":
        out["chart"] = s.chart.model_dump() if s.chart else {}
        if s.points:
            out["bullets"] = s.points
    if s.layout_id == "agenda":
        out["bullets"] = s.points
    if s.layout_id == "quote_full":
        out["title"] = s.title or "·"
    return out


def section_of(slide: dict, image: str | None = None, index: int = 0) -> dict:
    """Diapositiva guardada → datos para `scene.compose` (tolerante: también las de siempre, con cualquier hueco vacío). `index`: qué número de separador es."""
    lay = TO_SECTION[slide["layout"]]
    out = {k: slide[k] for k in ("title", "subtitle", "left_title", "left", "right_title", "right", "kpis", "cards", "table", "steps", "chart", "quote", "author", "source", "look") if slide.get(k)}
    if slide.get("bullets") and lay in ("bullets", "data_story", "agenda", "image"):
        out["points"] = slide["bullets"]
    if slide["layout"] == "section":
        out |= {"variant": "section", **({"index": index} if index else {})}
    if lay == "quote_full" and out.get("title") == "·":
        out.pop("title")
    if image:
        out["src"] = image
    return {**out, "layout_id": lay}


# ── documentos ──
def _bid(sid: str, k: str) -> str:
    """Id de bloque estable a partir de la sección: volver a montar la misma sección no cambia los ids."""
    return "b" + hashlib.sha256(f"{sid}/{k}".encode()).hexdigest()[:10]


def blocks_of(s: Section, lang: str = "es", *, level: int = 1) -> list[dict]:
    w = words(lang)
    out: list[dict] = []

    def add(kind: str, **kw):
        out.append({"id": _bid(s.id, str(len(out))), "type": kind, **kw})
    add("heading", level=level, text=s.title or (s.author if s.layout_id == "quote_full" else "") or w[7])
    k = s.layout_id
    if s.subtitle:
        add("paragraph", text=s.subtitle)
    if k == "split_50_50":
        for rotulo, xs in ((s.left_title, s.left), (s.right_title, s.right)):
            if rotulo:
                add("heading", level=min(level + 1, 3), text=rotulo)
            add("list", items=xs)
    elif k == "cards":
        add("list", items=[f"**{x.title}.** {x.text}" if x.text else x.title for x in s.cards])
    elif k == "agenda":
        add("list", ordered=True, items=s.points)
    elif k == "kpi_3col":
        con = any(x.delta for x in s.kpis)
        add("table", header=list(w[:3] if con else w[:2]), rows=[[x.label, x.value, *([x.delta] if con else [])] for x in s.kpis])
    elif k == "comparison_table" and s.table:
        add("table", header=s.table.header, rows=s.table.rows)
    elif k == "timeline":
        cols = [any(x.when for x in s.steps), True, any(x.text for x in s.steps)]
        add("table", header=[c for c, si in zip(w[3:6], cols, strict=True) if si], rows=[[v for v, si in zip((x.when, x.title, x.text), cols, strict=True) if si] for x in s.steps])
    elif k == "data_story" and s.chart:
        add("chart", text=s.title, chart=s.chart.model_dump())
    elif k == "quote_full":
        add("callout", tone="info", text=f"«{s.quote}»" + (f" {s.author}" if s.author else ""))
    if s.points and k in ("data_story", "hero"):
        add("list", items=s.points)
    if s.notes:
        add("paragraph", text=s.notes)
    if s.source:
        add("paragraph", text=f"*{w[6]}: {s.source}*")
    return out


# ── hojas ──
def _cell(v: str):
    """Texto → número solo si la celda es exactamente una cifra sin unidad; «24 h» sigue siendo texto."""
    from app.environments.blueprint import number
    n = number(v) if v and not v.strip(" 0123456789.,+-−\u00a0\u202f") else None
    if n is None:
        return "'" + v if v[:1] in ("=", "+", "-", "@") else v
    return int(n) if n == int(n) else n


def _col(i: int) -> str:
    return chr(65 + i)


def sheet_of(s: Section, name: str, lang: str = "es") -> dict:
    """Una pestaña: título en la fila 1, tabla desde la 3 y, en columnas numéricas, un total con fórmula viva."""
    w = words(lang)
    k = s.layout_id
    header: list[str] = []
    rows: list[list] = []
    if k == "kpi_3col":
        header, rows = list(w[:3]), [[x.label, _cell(x.value), _cell(x.delta)] for x in s.kpis]
    elif k == "comparison_table" and s.table:
        header, rows = list(s.table.header), [[r[0], *[_cell(c) for c in r[1:]]] for r in s.table.rows]
    elif k == "timeline":
        header, rows = list(w[3:6]), [[x.when, x.title, x.text] for x in s.steps]
    elif k == "cards":
        header, rows = [w[4], w[5]], [[x.title, x.text] for x in s.cards]
    elif k == "data_story" and s.chart:
        header = [w[8], *[x.name for x in s.chart.series]]
        rows = [[c, *[int(x.values[i]) if x.values[i] == int(x.values[i]) else x.values[i] for x in s.chart.series]] for i, c in enumerate(s.chart.categories)]
    else:
        rows = [[t] for t in ([s.subtitle] if s.subtitle else []) + [*s.left, *s.right, *s.points] + ([s.quote] if s.quote else []) + ([s.author] if s.author else [])]
    ncol = max([len(header), 2] + [len(r) for r in rows])
    body = [[s.title or name], []] + ([header] if header else []) + rows
    last = 3 + len(rows)
    out = {"name": name}
    if header:
        nums = [j for j in range(1, len(header)) if rows and all(isinstance(r[j], (int, float)) for r in rows if len(r) > j and r[j] != "")]
        out |= {"header_rows": 3, "freeze": {"rows": 3, "cols": 1}, "cols": [{"type": "auto", **({"format": _num_format(rows, j)} if j in nums else {})} for j in range(len(header))]}
        out["cf"] = [{"range": f"A3:{_col(len(header) - 1)}3", "op": "not_empty", "style": {"bold": True}}]
        if len(rows) > 2:
            out["filter"] = f"A3:{_col(len(header) - 1)}{last}"
        if k == "comparison_table" and len(rows) > 2:
            out["cf"] += [{"range": f"{_col(j)}4:{_col(j)}{last}", "op": "bar"} for j in nums[:1]]
        if k == "data_story" and s.chart:
            out["charts"] = [{"kind": s.chart.kind, "title": s.title[:120], "range": f"A3:{_col(1 if s.chart.kind == 'pie' else len(header) - 1)}{last}", "at": f"{_col(min(25, len(header) + 1))}3"}]
            out["cf"].append({"range": f"B4:B{last}", "op": "bar"})
    if k == "data_story" and len(rows) > 1:
        body.append(["Total", *[f"=SUM({_col(j)}4:{_col(j)}{last})" for j in range(1, len(header))]])
        out["cf"].append({"range": f"A{last + 1}:{_col(len(header) - 1)}{last + 1}", "op": "not_empty", "style": {"bold": True}})
    if s.source:
        body += [[], [f"{w[6]}: {s.source}"]]
    return {**out, "columns": max(ncol, 6), "rows": [[*r, *[""] * (max(ncol, 6) - len(r))] for r in body]}


def _num_format(rows: list[list], j: int) -> str:
    return "int" if all(isinstance(r[j], int) for r in rows if len(r) > j and r[j] != "") else "dec"


def sheet_name(title: str, used: set[str], fallback: str) -> str:
    import re
    base = " ".join(re.sub(r"[\[\]:*?/\\'!]+", " ", title).split())[:28].strip() or fallback
    n, i = base, 2
    while n.casefold() in used:
        n, i = f"{base[:25]} {i}", i + 1
    used.add(n.casefold())
    return n


# ── diseño ──
def size_of(preset: str | None) -> tuple[int, int]:
    return PRESETS.get(preset or "") or SIZES.get(preset or "") or PRESETS["ig_post"]


def board_of(s: Section, st: Style, w: int, h: int, lang: str = "es") -> dict:
    b = _scene.compose(s.model_dump(), st, w, h, lang=lang, id=s.id).board
    b["name"] = (s.title or s.quote or s.id)[:60]
    b["source"] = svg_from_board(b)
    return b


# ── pizarra ──
def group_of(s: Section, st: Style, x: int, y: int) -> tuple[list[dict], list[dict], dict, int]:
    """(notas, conectores, grupo, ancho). Los pasos van en cadena; lo demás, en columna."""
    c = st.colors
    textos = [": ".join(t for t in (q.when, q.title) if t) + (f"\n{q.text}" if q.text else "") for q in s.steps] if s.layout_id == "timeline" else \
        [f"{q.value}\n{q.label}" for q in s.kpis] if s.layout_id == "kpi_3col" else [f"{q.title}\n{q.text}".strip() for q in s.cards] if s.layout_id == "cards" else [*s.left, *s.right, *s.points] or ([s.quote] if s.quote else []) or ([s.subtitle] if s.subtitle else [])
    if s.layout_id == "comparison_table" and s.table:
        textos = [" · ".join(v for v in r if v) for r in s.table.rows]
    if s.layout_id == "data_story" and s.chart:
        textos = [f"{k}: {_scene.fmt(s.chart.series[0].values[i])}" for i, k in enumerate(s.chart.categories)] + s.points
    base = {"w": 240, "group": s.id}
    nodes = [{"id": f"{s.id}-0"[:24], "kind": "shape", "shape": "rect", "text": s.title or s.author or s.id, "x": x, "y": y, "h": 72, "color": c["surface"], **base}]
    yy = y + 100
    for i, t in enumerate(textos[:12], 1):
        alto = 60 + 18 * (len(t) // 30 + t.count("\n"))
        nodes.append({"id": f"{s.id}-{i}"[:24], "kind": "note", "text": t[:300], "x": x, "y": yy, "h": alto, "color": c["background"], **base})
        yy += alto + 28
    edges = [{"id": f"{s.id}-e{i}"[:24], "from": a["id"], "to": b["id"], "label": ""} for i, (a, b) in enumerate(zip(nodes[1:], nodes[2:], strict=False), 1)] if s.layout_id == "timeline" else []
    return nodes, edges, {"id": s.id, "label": (s.title or s.id)[:80], "color": c["surface"]}, 240


# ── datos ──
def widgets_of(s: Section) -> list[dict]:
    if s.layout_id == "hero" or not s.sql:
        return []
    kind = {"kpi_3col": "stat", "data_story": s.chart.kind if s.chart else "bar"}.get(s.layout_id, "table")
    return [{"id": s.id[:20], "kind": kind, "title": s.title, "sql": s.sql}]


# ── página ──
def html_of(s: Section, st: Style, lang: str = "es") -> str:
    e, w, k = escape, words(lang), s.layout_id
    h = "h1" if k == "hero" else "h2"
    cab = f"<{h}>{e(s.title)}</{h}>" if s.title and k != "quote_full" else ""
    li = lambda xs: "<ul>" + "".join(f"<li>{e(x)}</li>" for x in xs) + "</ul>" if xs else ""      # noqa: E731
    if k == "hero":
        body = f"<p class='lead'>{e(s.subtitle)}</p>" if s.subtitle else ""
    elif k == "split_50_50":
        body = "<div class='g2'>" + "".join("<div>" + (f"<h3>{e(r)}</h3>" if r else "") + li(xs) + "</div>" for r, xs in ((s.left_title, s.left), (s.right_title, s.right))) + "</div>"
    elif k == "cards":
        body = "<div class='g3 fx'>" + "".join(f"<div><h3>{e(q.title)}</h3>" + (f"<p>{e(q.text)}</p>" if q.text else "") + "</div>" for q in s.cards) + "</div>"
    elif k == "agenda":
        body = "<ol>" + "".join(f"<li>{e(x)}</li>" for x in s.points) + "</ol>"
    elif k == "kpi_3col":
        body = "<div class='g3'>" + "".join(f"<div><strong class='num'>{e(q.value)}</strong><span>{e(q.label)}</span>" + (f"<small>{e(q.delta)}</small>" if q.delta else "") + "</div>" for q in s.kpis) + "</div>"
    elif k == "timeline":
        body = "<ol class='tl'>" + "".join("<li>" + (f"<small>{e(q.when)}</small>" if q.when else "") + f"<h3>{e(q.title)}</h3>" + (f"<p>{e(q.text)}</p>" if q.text else "") + "</li>" for q in s.steps) + "</ol>"
    elif k == "quote_full":
        body = f"<blockquote>«{e(s.quote)}»</blockquote>" + (f"<p class='by'>{e(s.author)}</p>" if s.author else "")
    elif k == "data_story" and s.chart:
        svg = svg_from_board(_scene.chart_board(s.chart.model_dump(), st, lang=lang)).replace(' width="800" height="420"', "", 1)
        body = f"<div class='fig'>{svg}{li(s.points)}</div>"
    else:
        t = s.table
        body = ("<div class='tb'><table><thead><tr>" + "".join(f"<th>{e(x)}</th>" for x in t.header) + "</tr></thead><tbody>"
                + "".join("<tr>" + "".join(f"<td>{e(x)}</td>" for x in r) + "</tr>" for r in t.rows) + "</tbody></table></div>") if t else ""
    pie = f"<p class='src'>{e(w[6])}: {e(s.source)}</p>" if s.source else ""
    return f"<section id='{s.id}' data-layout='{k}'>{cab}{body}{pie}</section>"


def page_css(st: Style) -> str:
    v = ";".join(f"{k}:{x}" for k, x in css_tokens(st).items())
    return (f".pg{{{v};background:var(--background);color:var(--text);font-family:var(--font-body);line-height:1.55}}.pg section{{max-width:68rem;margin:0 auto;padding:clamp(2.5rem,7vw,5.5rem) clamp(1.25rem,5vw,3rem)}}"
            ".pg h1,.pg h2,.pg h3{font-family:var(--font-heading);line-height:1.15;margin:0 0 .6em;overflow-wrap:break-word}.pg h1{font-size:clamp(2.2rem,6vw,4.2rem);max-width:18ch}.pg h2{font-size:clamp(1.5rem,3.4vw,2.3rem)}.pg h3{font-size:1.1rem;margin:.2em 0}"
            ".pg .lead{font-size:clamp(1.1rem,2.2vw,1.4rem);color:var(--muted);max-width:48ch}.pg ul{padding-left:1.1em;margin:0}.pg li{margin:.45em 0}.pg li::marker{color:var(--primary)}"
            ".pg .g2,.pg .g3{display:grid;gap:2rem}.pg .g3>div{border-top:1px solid var(--border);padding-top:1rem;display:flex;flex-direction:column;gap:.3rem}.pg .num{font-family:var(--font-heading);font-size:clamp(2rem,5vw,3.2rem);line-height:1.1;color:var(--primary)}"
            ".pg small,.pg .src,.pg .by{color:var(--muted)}.pg .src{font-size:.85rem;margin-top:1.5rem}.pg .tb{overflow-x:auto}.pg table{border-collapse:collapse;width:100%}.pg th{background:var(--surface);border-bottom:2px solid var(--primary)}"
            ".pg td{border-bottom:1px solid var(--border)}.pg th,.pg td{text-align:left;padding:.65em .8em}.pg .tl{list-style:none;padding:0;margin:0;display:grid;gap:1.5rem}.pg .tl li{border-top:2px solid var(--primary);padding-top:.7rem;margin:0}"
            ".pg .tl p{margin:0;color:var(--muted)}.pg blockquote{font-family:var(--font-heading);font-size:clamp(1.5rem,4vw,2.6rem);line-height:1.3;margin:0;max-width:24ch}.pg .fig svg{width:100%;height:auto;display:block}.pg .fig ul{margin-top:1.2rem}"
            "@media(min-width:48rem){.pg .g2{grid-template-columns:1fr 1fr}.pg .g3{grid-template-columns:repeat(3,1fr)}.pg .tl{grid-auto-flow:column;grid-auto-columns:1fr}}")


# ── todo junto ──
def build(bp: Blueprint, st: Style, *, preset: str | None = None) -> dict:
    k, lang = bp.env_type, bp.lang
    if k == "slides":
        return {"title": bp.title, "lang": lang, "theme": {**to_content(st), "master": "plain"}, "slides": [slide_of(s) for s in bp.sections]}
    if k == "docs":
        secs = bp.sections
        blocks: list[dict] = []
        if secs[0].layout_id == "hero" and secs[0].title.strip() == bp.title.strip()[:120] and secs[0].subtitle:
            blocks.append({"id": _bid(secs[0].id, "intro"), "type": "paragraph", "text": secs[0].subtitle})
            secs = secs[1:]
        for s in secs:
            blocks += blocks_of(s, lang)
        return {"title": bp.title, "lang": lang, "cover": len(secs) >= 3, "theme": to_content(st), "blocks": blocks or [{"id": _bid("s", "0"), "type": "paragraph", "text": ""}]}
    if k == "sheet":
        used: set[str] = set()
        return {"version": 2, "active": 0, "theme": to_content(st), "sheets": [sheet_of(s, sheet_name(s.title, used, s.id), lang) for s in bp.sections[:20]]}
    if k == "design":
        w, h = size_of(preset)
        return {"tokens": {kk: v for kk, v in css_tokens(st).items() if v.startswith("#")}, "artboards": [board_of(s, st, w, h, lang) for s in bp.sections]}
    if k == "whiteboard":
        nodes, edges, groups, x = [], [], [], 60
        for s in bp.sections:
            n, e, g, w = group_of(s, st, x, 80)
            nodes, edges, groups, x = nodes + n, edges + e, [*groups, g], x + w + 100
        board_layout.route(nodes, edges)
        return {"nodes": nodes, "edges": edges, "groups": groups, "theme": to_content(st)}
    if k == "data":
        return {"source": bp.source, "lang": lang, "theme": to_content(st), "widgets": [w for s in bp.sections for w in widgets_of(s)][:12]}
    return {"html": f"<style>{page_css(st)}</style><main class='pg'>" + "".join(html_of(s, st, lang) for s in bp.sections) + "</main>"}
