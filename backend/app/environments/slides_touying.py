"""slides_touying.py — modo técnico: la presentación como PDF hecho con Typst y Touying, con pasos, ecuaciones, diagramas y notas del orador.

Las viñetas aparecen de una en una (`#pause`), las dos columnas avanzan a la vez (`#meanwhile`), la cronología es un diagrama de Fletcher y los
gráficos se dibujan con CeTZ. Lo que va entre `$…$` en un texto es una ecuación en la notación de Typst. Necesita los complementos Typst y
Touying: sin ellos `available()` es falso y la presentación sale por el camino visual."""
from __future__ import annotations

import re

from app.environments import chart_forge, scene, typst_engine
from app.environments.design_system import Style, to_typst
from app.environments.typst_engine import lit

TOUYING, CETZ, FLETCHER = "touying:0.8.1", "cetz:0.5.3", "fletcher:0.6.0"
_MATH = re.compile(r"\$([^$\n]{1,200})\$")
_SAFE = re.compile(r"^[\w\s+\-*/^=<>()\[\]{}|.,;:!'&~\u0370-\u03ff\u2100-\u22ff]+$")


def available() -> bool:
    return typst_engine.available() and typst_engine.has_packages(TOUYING, CETZ, FLETCHER)


def rich(text) -> str:
    """Texto con ecuaciones. Dentro de una ecuación no puede haber código: con `#`, comillas o barras invertidas se queda como texto."""
    t, out, pos = str(text or ""), [], 0
    for m in _MATH.finditer(t):
        cuerpo = m.group(1).strip()
        precio = not cuerpo or cuerpo[0].isdigit() and not re.search(r"[=^_+*/<>]", cuerpo)        # «$5 y $10» no es una ecuación
        if precio or not _SAFE.match(cuerpo) or any(cuerpo.count(a) != cuerpo.count(b) for a, b in ("()", "[]", "{}")):
            continue
        out += [f"#text({lit(t[pos:m.start()])})" if m.start() > pos else "", f"${cuerpo}$"]
        pos = m.end()
    return "".join(out) + (f"#text({lit(t[pos:])})" if pos < len(t) else "")


def _steps(items: list[str]) -> str:
    return "\n#pause\n".join(f"- {rich(i)}" for i in items if str(i).strip())


def _flow(steps: list[dict]) -> str:
    """Cronología como diagrama: nodos en fila (o en dos filas si son muchos) unidos por flechas que aparecen paso a paso."""
    n = len(steps)
    ancho = 24.5 / min(n, 6) - 1.2
    nodos = []
    for i, s in enumerate(steps):
        cuerpo = (f'#text(size: 0.62em, fill: ds.at("primary"), weight: "bold")[{rich(s.get("when"))}]#linebreak()' if s.get("when") else "") + f"#strong[{rich(s['title'])}]"
        cuerpo += f'#linebreak()#text(size: 0.6em, fill: ds.at("muted"))[{rich(s.get("text"))}]' if s.get("text") else ""
        nodos.append((f'edge(({i - 1}, 0), ({i}, 0), "-|>", stroke: 1.2pt + ds.at("border")), ' if i else "")
                     + f'node(({i}, 0), align(left, block(width: {ancho:.2f}cm, text(size: 0.72em)[{cuerpo}])), fill: ds.at("surface"), stroke: 0.8pt + ds.at("border"), corner-radius: 3pt, inset: 8pt)')
    return "#align(center + horizon, diagram(spacing: (1.1cm, 1cm), " + ", pause, ".join(nodos) + "))"


def _chart(c: dict, lang: str) -> str:
    cats, ser, kind = c.get("categories") or [], c.get("series") or [], c.get("kind", "bar")
    vals = [float(v) for s in ser for v in s["values"]]
    if not cats or not vals:
        return ""
    if kind == "waterfall" and (ap := chart_forge.stacked(cats, ser[0]["values"])):
        ps = chart_forge.waterfall(cats, ser[0]["values"])
        vals = [v for p in ps for v in (p["start"], p["end"])]
    else:
        ap = None
    ts = scene._ticks(min(0.0, *vals), max(0.0, *vals))                             # noqa: SLF001 — la misma escala que el gráfico del visor
    w, h, lo, hi = 15.0, 7.4, ts[0], ts[-1]
    y = lambda v: h * (v - lo) / (hi - lo)                                          # noqa: E731
    col = lambda j: f'ds.at("chart-{j % 6 + 1}")'                                   # noqa: E731
    out = ["import cetz.draw: *"]
    for t in ts:
        out += [f'line((0, {y(t):.3f}), ({w}, {y(t):.3f}), stroke: 0.6pt + ds.at("border"))', f'content((-0.2, {y(t):.3f}), text(size: 0.55em, fill: ds.at("muted"), {lit(scene.fmt(t, lang))}), anchor: "east")']
    paso = w / len(cats)
    for i, k in enumerate(cats):
        out.append(f'content(({(i + 0.5) * paso:.3f}, -0.3), text(size: 0.55em, {lit(k)}), anchor: "north")')
    if ap:
        an = min(paso * 0.66, 1.8)
        for i, p in enumerate(ps):
            x0 = (i + 0.5) * paso - an / 2
            tono = {"total": "chart-1", "up": "positive", "down": "negative"}[p["kind"]]
            out.append(f'rect(({x0:.3f}, {y(p["start"]):.3f}), ({x0 + an:.3f}, {y(p["end"]):.3f}), fill: ds.at("{tono}"), stroke: none)')
        ser = []
    for j, s in enumerate(ser):
        pts = [((i + 0.5) * paso, y(float(v))) for i, v in enumerate(s["values"][:len(cats)])]
        if kind == "line":
            out.append("line(" + ", ".join(f"({a:.3f}, {b:.3f})" for a, b in pts) + f", stroke: 2pt + {col(j)})")
            out += [f'circle(({a:.3f}, {b:.3f}), radius: 0.09, fill: {col(j)}, stroke: none)' for a, b in pts]
        else:                                                                       # el reparto de una tarta también se lee en barras
            an = min(paso * 0.72 / len(ser), 1.6)
            for i, (a, b) in enumerate(pts):
                x0 = a - an * len(ser) / 2 + j * an
                out.append(f"rect(({x0:.3f}, {y(0):.3f}), ({x0 + an * 0.95:.3f}, {b:.3f}), fill: {col(i if kind == 'pie' else j)}, stroke: none)")
        if len(ser) > 1:
            out += [f"rect(({j * 3.2:.2f}, {h + 0.55:.2f}), ({j * 3.2 + 0.28:.2f}, {h + 0.83:.2f}), fill: {col(j)}, stroke: none)", f'content(({j * 3.2 + 0.42:.2f}, {h + 0.69:.2f}), text(size: 0.55em, {lit(s["name"])}), anchor: "west")']
    return "#cetz.canvas({" + "; ".join(out) + "})"


_HEAD = """#import "@preview/%s": *
#import themes.simple: *
#import "@preview/%s"
#import "@preview/%s" as fletcher: node, edge
#let diagram = touying-reduce.with(fletcher)
%s
#show: simple-theme.with(aspect-ratio: "16-9", primary: ds.at("primary"), footer: %s, config-page(fill: ds.at("background"), margin: (x: 1.7cm, top: 1.6cm, bottom: 1.3cm)), config-info(title: %s), config-colors(neutral-lightest: ds.at("background"), neutral-darkest: ds.at("text")))
#set document(title: %s)
#set text(font: font-body, size: 20pt, fill: ds.at("text"), lang: "%s", hyphenate: false)
#set list(marker: text(fill: ds.at("primary"))[•], spacing: 0.9em)
#show math.equation.where(block: false): set text(size: 1.05em)
#let titular(t) = block(below: 1.1em, text(font: font-heading, size: 1.5em, weight: "bold", t))
#let cifra(v, r, d) = block(width: 100%%, stroke: (top: 1.2pt + ds.at("border")), inset: (top: 14pt), { text(font: font-heading, size: 2.6em, weight: "bold", fill: ds.at("primary"), v); linebreak(); r; if d != none { linebreak(); text(size: 0.75em, fill: ds.at("muted"), d) } })
"""


def to_source(items: list[dict], st: Style, *, title: str, lang: str = "es", footer: str = "") -> str:
    out = [_HEAD % (TOUYING, CETZ, FLETCHER, to_typst(st), f"text({lit(footer)})", lit(title), lit(title), lang)]
    for it in items:
        s, notes = it["section"], str(it.get("notes") or "")
        k, tit = s.get("layout_id"), f"#titular[{rich(s.get('title'))}]" if s.get("title") else ""
        cuerpo = ""
        if k == "hero":
            cuerpo = f'#v(1fr)#line(length: 2cm, stroke: 4pt + ds.at("primary"))#text(font: font-heading, size: 2.4em, weight: "bold")[{rich(s.get("title"))}]' + \
                (f'\n\n#text(size: 1.05em, fill: ds.at("muted"))[{rich(s["subtitle"])}]' if s.get("subtitle") else "") + "#v(1.6fr)"
            tit = ""
        elif k == "split_50_50":
            izq, der = (f"#strong[{rich(s[r])}]\n\n" if s.get(r) else "" for r in ("left_title", "right_title"))
            cuerpo = f"#grid(columns: (1fr, 1fr), gutter: 1.4cm)[\n{izq}{_steps(s.get('left') or [])}\n][\n#meanwhile\n{der}{_steps(s.get('right') or [])}\n]"
        elif k == "cards":
            fichas = s.get("cards") or []
            cuerpo = f"#v(0.6fr)#grid(columns: (1fr,) * {3 if len(fichas) in (3, 5, 6) else 2}, gutter: 0.7cm, " + ", ".join(
                f'block(width: 100%, fill: ds.at("surface"), stroke: 0.8pt + ds.at("border"), radius: 4pt, inset: 14pt)[#strong[{rich(q["title"])}]' + (f'#linebreak()#text(size: 0.72em, fill: ds.at("muted"))[{rich(q["text"])}]' if q.get("text") else "") + "]"
                for q in fichas) + ")#v(1fr)"
        elif k == "kpi_3col":
            cuerpo = "#v(1fr)#grid(columns: (1fr,) * 3, gutter: 1.2cm, " + ", ".join(f"cifra({lit(q['value'])}, {lit(q['label'])}, {lit(q['delta']) if q.get('delta') else 'none'})" for q in s.get("kpis") or []) + ")#v(1.4fr)"
        elif k == "comparison_table" and s.get("table"):
            t = s["table"]
            n = max(len(r) for r in [t.get("header") or [], *(t.get("rows") or [])])
            celda = lambda v: f"[{rich(v)}]"                                        # noqa: E731
            fila = lambda r: ", ".join(celda(v) for v in [*r, *[""] * (n - len(r))])    # noqa: E731
            cuerpo = f'#text(size: 0.82em, table(columns: (1fr,) * {n}, stroke: none, inset: 9pt, align: left, ' + (f'table.header({", ".join("strong(" + celda(v) + ")" for v in [*t["header"], *[""] * (n - len(t["header"]))])}), table.hline(stroke: 1.5pt + ds.at("primary")), ' if t.get("header") else "") \
                + f', table.hline(stroke: 0.6pt + ds.at("border")), '.join(fila(r) for r in t.get("rows") or []) + "))"
        elif k == "timeline":
            cuerpo = _flow(s.get("steps") or []) if s.get("steps") else ""
        elif k == "data_story":
            g = _chart(s.get("chart") or {}, lang)
            cuerpo = f"#grid(columns: (auto, 1fr), gutter: 1cm)[{g}][\n{_steps(s['points'])}\n]" if s.get("points") else f"#align(center)[{g}]"
        elif k == "quote_full":
            cuerpo = f'#v(1fr)#block(width: 86%, text(font: font-heading, size: 1.8em)[«{rich(s.get("quote"))}»])' + (f'\n#text(fill: ds.at("muted"))[{rich(s["author"])}]' if s.get("author") else "") + "#v(1.4fr)"
        elif s.get("points"):
            cuerpo = _steps(s["points"])
        if s.get("source"):
            cuerpo = f'#place(bottom + left, dy: -0.25cm, text(size: 0.55em, fill: ds.at("muted"))[{rich(s["source"])}])\n' + cuerpo      # antes de los pasos: se ve en todos
        nota = f"\n#speaker-note[{rich(notes)}]" if notes else ""
        out.append(f"#slide[\n{tit}\n{cuerpo}{nota}\n]\n")
    return "\n".join(out)


def to_pdf(items: list[dict], st: Style, *, title: str, lang: str = "es", footer: str = "") -> bytes:
    return typst_engine.compile(to_source(items, st, title=title, lang=lang, footer=footer))
