"""scene.py — de una sección a un lienzo: la ÚNICA geometría de los diseños bloqueados.

`compose(sección, estilo, ancho, alto)` coloca el contenido en la retícula de 12 columnas y devuelve una `Scene`: un artboard con capas
(`environments/layers.py` lo dibuja en SVG, PNG y PDF) y la lista de objetos nativos (gráficos, tablas y listas) para que el PPTX los ponga
editables en el mismo sitio. Presentaciones, Diseño, las miniaturas del editor de Blueprint y las comprobaciones visuales salen de aquí.

Los lienzos verticales (historia, cartel) apilan las columnas; la posición sigue sin elegirse a mano. Los textos se miden con la misma
fuente con la que se dibujan y bajan de tamaño hasta un mínimo legible; si ni así caben, queda dicho en `overflow`."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from app.environments import asset_kit, chart_forge
from app.environments import blueprint as _bp
from app.environments.color import contrast, mix, readable_on
from app.environments.design_system import Style
from app.environments.layers import ICONS, _font, fit
from app.environments.scene_motifs import DECORADO, _disc, _motif, _poly, deep, panel  # noqa: F401 — deep y panel los usan también aci y slides_engine

W, H = 1280, 720                                       # 1 px = 1/96 de pulgada: 13,333 × 7,5 pulgadas
GUTTER = 24
CLASS = {"serif": "serif", "sans-serif": "sans", "monospace": "mono"}


# nombre de capa → campo de la sección que se edita al pulsarla y al que se le puede dar aspecto propio (`look`)
_FIELD = {"titulo": "title", "subtitulo": "subtitle", "izquierda": "left", "derecha": "right", "puntos": "bullets", "lectura": "bullets", "cita": "quote", "autor": "author", "tabla": "table",
          "grafico": "chart", "cifra": "kpis", "rotulo": "kpis", "variacion": "kpis", "cuando": "steps", "paso": "steps", "detalle": "steps",
          "ficha": "cards", "explicacion": "cards", "icono": "cards"}
_ENTERO = {"rotulo-izquierda": "left_title", "rotulo-derecha": "right_title"}


def field_of(name: str) -> str | None:
    return _ENTERO.get(name) or _FIELD.get(name, _FIELD.get(name.split("-")[0]))


@dataclass
class Scene:
    board: dict
    natives: list[dict] = field(default_factory=list)   # {kind: chart|table|list, x, y, w, h, data, layers: [ids]}
    roles: dict[str, str] = field(default_factory=dict)  # id de capa → heading | body
    slots: dict[str, tuple[float, float, float, float]] = field(default_factory=dict)
    overflow: list[str] = field(default_factory=list)
    style: Style | None = None                          # solo si esta vista lleva un fondo propio y sus colores cambian con él


class _Canvas:
    def __init__(self, st: Style, w: int, h: int, look: dict | None = None):
        self.st, self.w, self.h, self.look = st, w, h, look or {}
        self.tall = h > w * 1.1
        self.k = min(w / W, h / H) if not self.tall else min(w / 720, h / 1100)      # escala tipográfica respecto a la diapositiva de 1280 × 720
        self.m = round(64 * min(w / W, h / H) if not self.tall else w * 0.08)
        self.layers: list[dict] = []
        self.scene = Scene({"id": "a1", "name": "", "kind": "svg", "width": w, "height": h, "background": st.colors["background"], "layers": self.layers})
        self.n = 0
        self.pie = "muted"                                 # color del pie: cambia en las vistas a sangre

    # ── retícula ──
    def cell(self, col: float, row: float, cols: float, rows: float) -> tuple[float, float, float, float]:
        g = GUTTER * self.k
        cw = (self.w - 2 * self.m - 11 * g) / 12
        rh = (self.h - 2 * self.m) / 12
        return self.m + col * (cw + g), self.m + row * rh, cols * cw + (cols - 1) * g, rows * rh

    def slot(self, layout: str, name: str) -> tuple[float, float, float, float]:
        box = self.cell(*_bp.GRID[layout][name])
        self.scene.slots[name] = box
        return box

    # ── piezas ──
    def _id(self, name: str) -> str:
        self.n += 1
        return f"{name}-{self.n}"

    def add(self, name: str, **ly) -> dict:
        ly = {"id": self._id(name), "name": name, **{k: (round(v, 1) if isinstance(v, float) else v) for k, v in ly.items()}}
        self.layers.append(ly)
        return ly

    def own(self, name: str) -> dict:
        """El aspecto que la persona ha dado a ese campo; vacío si va con el tema."""
        o = self.look.get(field_of(name) or "", {})
        return {k: v for k, v in o.items() if k not in ("color", "bold")} if name in _SECUNDARIOS else o

    def rect(self, name, x, y, w, h, fill, **kw):
        return self.add(name, type="rect", x=x, y=y, w=max(w, 0), h=max(h, 0), fill=fill, **kw)

    def line(self, name, x1, y1, x2, y2, stroke, width=1.0):
        return self.add(name, type="line", x=x1, y=y1, w=x2 - x1, h=y2 - y1, stroke=stroke, strokeWidth=width)

    def text(self, name, x, y, w, h, text, size, *, small=None, role="body", color="text", bold=False, align="left", lines=6, valign="top"):
        """Texto medido: el mayor tamaño entre `size` y `small` con el que cabe. Devuelve (capa, alto real)."""
        text = _clean(text)
        if not text:
            return None, 0.0
        o = self.own(name)
        role, color, bold, align = o.get("font", role), o.get("color", color), o.get("bold", bold), o.get("align", align)
        family = CLASS[self.st.fonts[role][1]]
        e = 1 if name in _MEDIDOS else o.get("scale", 1)
        big = size * self.k * e
        low = min(big, max(11 * min(1, self.k * 1.2), (small or size * 0.62) * self.k * min(1, e)))
        txt, tam, alto = fit(text, w, h, big, low, bold=bold, font=family, lineas=lines)
        n = txt.count("\n") + 1
        ancho = max(_font(tam, bold, family, t).getlength(t) for t in txt.split("\n"))
        if alto > h * 1.02 or n > lines or ancho > w * 1.02:
            self.scene.overflow.append(name)
        yy = y + {"top": 0, "middle": (h - alto) / 2, "bottom": h - alto}[valign]
        ly = self.add(name, type="text", x=x, y=max(yy, y) if valign != "bottom" else yy, w=w, h=max(alto, tam * 1.25), text=txt, fontSize=tam, fontWeight="bold" if bold else "normal",
                      align=align, font=family, color=self.st.colors.get(color, color))
        self.scene.roles[ly["id"]] = role
        return ly, float(alto)

    def bullets(self, name, x, y, w, h, items, size=22):
        """Lista: todas las líneas al mismo tamaño. En PPTX es UNA caja con viñetas de verdad."""
        items = [_clean(i) for i in items if str(i).strip()]
        if not items:
            return
        o = self.own(name)
        role, color, bold = o.get("font", "body"), self.st.colors.get(o.get("color"), o.get("color")) or self.st.colors["text"], o.get("bold", False)
        family, sangria = CLASS[self.st.fonts[role][1]], 0.9
        t = size * self.k * o.get("scale", 1)
        low = min(t, max(12 * min(1, self.k * 1.2), 13 * self.k))
        while True:
            filas = [fit(i, w - sangria * t, 1e9, t, t, bold=bold, font=family, lineas=99) for i in items]
            gap = 0.55 * t * o.get("space", 1)
            alto = sum(f[2] for f in filas) + gap * (len(filas) - 1)
            if alto <= h or t <= low:
                break
            t = max(low, t * 0.94)
        if alto > h * 1.02:
            self.scene.overflow.append(name)
        ids, yy, d = [], y, t * 0.26
        for (txt, tam, a), _ in zip(filas, items, strict=True):
            ids.append(self.rect(f"{name}-marca", x, yy + tam * 0.68 - d / 2, d, d, self.st.colors["primary"])["id"])
            ly = self.add(name, type="text", x=x + sangria * t, y=yy, w=w - sangria * t, h=float(a), text=txt, fontSize=tam, fontWeight="bold" if bold else "normal", font=family, color=color, align=o.get("align", "left"))
            self.scene.roles[ly["id"]] = role
            ids.append(ly["id"])
            yy += a + gap
        self.scene.natives.append({"kind": "list", "x": x, "y": y, "w": w, "h": min(h, yy - gap - y), "data": items, "size": t, "layers": ids,
                                   "look": {"color": color, "bold": bold, "role": role, "align": o.get("align", "left"), "gap": gap / t}})


_SECUNDARIOS = ("rotulo", "variacion", "detalle", "explicacion")      # acompañan a la cifra o al titular: no compiten con él en color ni en peso
_MEDIDOS = ("puntos",)                                 # `_rows` ya mide con su escala puesta: aplicarla otra vez la duplicaría
_UNIDAD = re.compile(r"(?<=\d) (?=(?:%|€|\$|£|h|min|s|km|kg|m|M|k|GB|MB|ms|px)(?:\W|$))")


def _clean(text) -> str:
    """Un solo espacio entre palabras y ninguna cifra separada de su unidad al partir la línea."""
    return _UNIDAD.sub("\u00a0", " ".join(str(text or "").split()))


def _widths(filas: list[list[str]], w: float, t: float, pad: float, fam: str) -> list[float]:
    """Ancho de cada columna: al menos su palabra más larga y, lo que sobra, según lo que lleva."""
    f = _font(t, True, fam, "")
    entero = [max(f.getlength(r[j]) for r in filas) * 1.08 + pad for j in range(len(filas[0]))]
    justo = [max((f.getlength(p) for r in filas for p in r[j].split(" ")), default=0) * 1.08 + pad for j in range(len(filas[0]))]
    if sum(entero) <= w or sum(justo) >= w:
        base = entero if sum(entero) <= w else justo
        return [w * x / sum(base) for x in base]
    falta = sum(e - j for e, j in zip(entero, justo, strict=True))
    return [j + (w - sum(justo)) * (e - j) / falta for e, j in zip(entero, justo, strict=True)]


# ── tablas y gráficos con primitivas ──────────────────────────────────────────────────────────
def _table(c: _Canvas, name: str, x, y, w, h, table: dict) -> None:
    st, start = c.st, len(c.layers)
    header, rows = [_clean(v) for v in table.get("header") or []], [[("" if v is None else _clean(v)) for v in r] for r in table.get("rows") or []]
    filas = ([header] if any(header) else []) + rows
    if not filas:
        return
    ncol = max(len(r) for r in filas)
    filas = [r + [""] * (ncol - len(r)) for r in filas]
    fam = CLASS[st.fonts["body"][1]]
    t = 25 * c.k
    low = min(t, max(10, 11 * c.k))
    while True:
        pad = t * 0.5
        ancho = _widths(filas, w, t, 2 * pad, fam)
        medidas = [[fit(v, a - 2 * pad, 1e9, t, t, bold=(i == 0 and bool(any(header))), font=fam, lineas=99) for v, a in zip(r, ancho, strict=True)] for i, r in enumerate(filas)]
        altos = [max(m[2] for m in f) + 1.3 * pad if any(v for v in r) else t * 1.6 for f, r in zip(medidas, filas, strict=True)]
        if sum(altos) <= h or t <= low:
            break
        t = max(low, t * 0.94)
    if sum(altos) > h * 1.02:
        c.scene.overflow.append(name)
    aire = min(0.62 * t, max(0.0, (h * 0.96 - sum(altos)) / len(altos)))               # con sitio de sobra las filas respiran en vez de dejar media vista vacía
    altos = [a + aire for a in altos]
    num = [all(_bp.number(r[j]) is not None or not r[j] for r in rows) and any(r[j:j + 1] != [""] for r in rows) for j in range(ncol)]
    yy = y
    for i, (r, m, a) in enumerate(zip(filas, medidas, altos, strict=True)):
        cab = i == 0 and any(header)
        if cab:
            c.rect(f"{name}-cabecera", x, yy, w, a, st.colors["primary"])
        elif (i % 2 == 0) == any(header):
            c.rect(f"{name}-banda", x, yy, w, a, st.colors["surface"])
        xx = x
        for j, (v, q) in enumerate(zip(r, m, strict=True)):
            if v:
                ly = c.add(f"{name}-celda", type="text", x=xx + pad, y=yy + 0.65 * pad + aire / 2, w=ancho[j] - 2 * pad, h=float(q[2]), text=q[0], fontSize=q[1], font=fam,
                           fontWeight="bold" if cab else "normal", align="right" if num[j] else "left", color=st.colors["on-primary" if cab else "text"])
                c.scene.roles[ly["id"]] = "body"
            xx += ancho[j]
        yy += a
        c.line(f"{name}-filete", x, yy, x + w, yy, st.colors["primary" if cab else "border"], 2 * c.k if cab else max(1, c.k))
    c.scene.natives.append({"kind": "table", "x": x, "y": y, "w": w, "h": yy - y, "data": {"header": header, "rows": rows}, "size": t, "widths": ancho, "heights": altos, "numeric": num,
                            "layers": [ly["id"] for ly in c.layers[start:]]})


def _ticks(lo: float, hi: float, n: int = 4) -> list[float]:
    if hi <= lo:
        hi = lo + 1
    raw = (hi - lo) / n
    mag = 10 ** math.floor(math.log10(raw))
    step = next(s * mag for s in (1, 2, 2.5, 5, 10) if s * mag >= raw * 0.999)
    a = math.floor(lo / step + 1e-9) * step
    out = [a]
    while out[-1] < hi - step * 1e-6:
        out.append(out[-1] + step)
    return out


def fmt(v: float, lang: str = "es") -> str:
    """Cifra corta para ejes y etiquetas, con los separadores del idioma."""
    a = abs(v)
    for lim, suf in ((1e9, " mil M" if lang in ("es", "ca") else "B"), (1e6, " M")):
        if a >= lim:
            v, a, s = v / lim, a / lim, suf
            break
    else:
        s = ""
    t = f"{v:,.0f}" if a >= 100 or v == round(v) else f"{v:,.2f}".rstrip("0").rstrip(".")
    return (t if lang in ("en", "zh") else t.replace(",", "\u0001").replace(".", ",").replace("\u0001", ".")) + s


def _chart(c: _Canvas, name: str, x, y, w, h, chart: dict, lang: str = "es") -> None:
    st, start = c.st, len(c.layers)
    cats, series, kind = [str(v) for v in chart.get("categories") or []], chart.get("series") or [], chart.get("kind", "bar")
    if not cats or not series:
        return
    col, lab, fam = st.charts(), 14 * c.k, CLASS[st.fonts["body"][1]]

    def label(txt, xx, yy, ww, align="left", color="muted", size=lab, bold=False):
        s = fit(txt, ww, size * 1.3, size, size * 0.8, font=fam, lineas=1)[0].split("\n")
        s = s[0] + ("…" if len(s) > 1 else "")
        ly = c.add(f"{name}-texto", type="text", x=xx, y=yy, w=ww, h=size * 1.25, text=s, fontSize=round(size, 1), font=fam, color=st.colors[color], align=align, fontWeight="bold" if bold else "normal")
        c.scene.roles[ly["id"]] = "body"
    if kind == "pie":
        vals = [max(0.0, float(v)) for v in series[0]["values"][:len(cats)]]
        total = sum(vals) or 1
        r = min(h / 2, w * 0.26)
        cx, cy, a = x + r, y + h / 2, -90.0
        for i, v in enumerate(vals):
            b = a + 360 * v / total
            if v:
                n = max(2, int((b - a) / 4))
                pts = [(math.cos(math.radians(a + (b - a) * j / n)), math.sin(math.radians(a + (b - a) * j / n))) for j in range(n + 1)]
                aro = [(500 + 500 * p, 500 + 500 * q) for p, q in pts] + [(500 + 290 * p, 500 + 290 * q) for p, q in reversed(pts)]
                c.add(f"{name}-sector", type="path", closed=True, x=cx - r, y=cy - r, w=2 * r, h=2 * r, points=[round(min(1000, max(0, z)), 1) for p in aro for z in p],
                      fill=col[i % 6] if i < 6 else mix(col[i % 6], st.colors["background"], 0.45), stroke=st.colors["background"], strokeWidth=max(1, 2 * c.k))
            a = b
        lh = min(lab * 2.2, h / max(1, len(cats)))
        y0 = cy - lh * len(cats) / 2
        for i, (k, v) in enumerate(zip(cats, vals, strict=False)):
            c.rect(f"{name}-clave", x + 2 * r + 32 * c.k, y0 + i * lh + (lh - lab) / 2, lab, lab, col[i % 6] if i < 6 else mix(col[i % 6], st.colors["background"], 0.45))
            label(f"{k} · {fmt(round(100 * v / total, 1), lang)} %", x + 2 * r + 32 * c.k + lab * 1.6, y0 + i * lh + (lh - lab * 1.25) / 2, w - 2 * r - 32 * c.k - lab * 1.6, color="text")
    elif kind == "waterfall":
        ps = chart_forge.waterfall(cats, series[0]["values"])
        ts = _ticks(min(0.0, *(min(p["start"], p["end"]) for p in ps)), max(0.0, *(max(p["start"], p["end"]) for p in ps)))
        lo, hi = ts[0], ts[-1]
        izq = max(_font(lab, False, fam, fmt(t, lang)).getlength(fmt(t, lang)) for t in ts) * 1.15 + 10 * c.k
        px, py, pw, ph = x + izq, y + lab * 1.4, w - izq, h - lab * 3.3
        Y = lambda v: py + ph * (hi - v) / (hi - lo)                                # noqa: E731, N806
        for t in ts:
            c.line(f"{name}-eje", px, Y(t), px + pw, Y(t), st.colors["border" if t or lo == 0 else "muted"], max(1, c.k))
            label(fmt(t, lang), x, Y(t) - lab * 0.62, izq - 8 * c.k, "right")
        paso = pw / len(ps)
        ancho = min(paso * 0.66, 120 * c.k)
        for i, p in enumerate(ps):
            bx = px + i * paso + (paso - ancho) / 2
            arriba, abajo = max(p["start"], p["end"]), min(p["start"], p["end"])
            c.rect(f"{name}-barra", bx, Y(arriba), ancho, max(1.0, Y(abajo) - Y(arriba)), {"total": col[0], "up": st.colors["positive"], "down": st.colors["negative"]}[p["kind"]])
            if i + 1 < len(ps):
                c.line(f"{name}-union", bx + ancho, Y(p["end"]), bx + paso, Y(p["end"]), st.colors["muted"], max(1, c.k))
            v = p["end"] if p["kind"] == "total" else p["end"] - p["start"]
            label(("+" if p["kind"] == "up" else "") + fmt(v, lang), bx - (paso - ancho) / 2, Y(arriba) - lab * 1.35, paso, "center", "text", bold=True)
            label(p["label"], px + i * paso, py + ph + lab * 0.6, paso * 0.98, "center")
    else:
        vals = [float(v) for s in series for v in s["values"]]
        ley = lab * 2 if len(series) > 1 or not re.fullmatch(r"(?:Serie|Series)?\s*\d*", str(series[0]["name"]).strip()) else 0       # una sola serie también dice qué mide
        if ley:
            xx = x
            for i, s in enumerate(series):
                ww = min(w / len(series), _font(lab, False, fam, s["name"]).getlength(s["name"]) * 1.1 + lab * 3)
                c.rect(f"{name}-clave", xx, y + lab * 0.2, lab * 0.85, lab * 0.85, col[i % 6])
                label(s["name"], xx + lab * 1.3, y, ww - lab * 1.6, color="text")
                xx += ww
        lo, hi = min(0.0, *vals), max(0.0, *vals)
        if kind == "line" and min(vals) > 0 and min(vals) > max(vals) * 0.6:
            lo = min(vals) - (max(vals) - min(vals)) * 0.3                          # una línea puede no empezar en cero; una barra, nunca
        ts = _ticks(lo, hi)
        lo, hi = ts[0], ts[-1]
        izq = max(_font(lab, False, fam, fmt(t, lang)).getlength(fmt(t, lang)) for t in ts) * 1.15 + 10 * c.k
        px, py, pw, ph = x + izq, y + ley + lab * 0.7, w - izq, h - ley - lab * 2.6
        Y = lambda v: py + ph * (hi - v) / (hi - lo)                                # noqa: E731, N806
        for t in ts:
            c.line(f"{name}-eje", px, Y(t), px + pw, Y(t), st.colors["border" if t or lo == 0 else "muted"], max(1, c.k))
            label(fmt(t, lang), x, Y(t) - lab * 0.62, izq - 8 * c.k, "right")
        paso = pw / len(cats)
        cada = max(1, math.ceil(max(_font(lab, False, fam, k).getlength(k) for k in cats) * 0.62 / max(1, paso)))
        for i, k in enumerate(cats):
            if i % cada == 0:
                label(k, px + i * paso - paso * (cada - 1) / 2, py + ph + lab * 0.6, paso * cada * 0.98, "center")
        if kind == "bar":
            ancho = min(paso * 0.72 / len(series), 110 * c.k)
            for j, s in enumerate(series):
                for i, v in enumerate(s["values"][:len(cats)]):
                    bx = px + i * paso + (paso - ancho * len(series)) / 2 + j * ancho
                    c.rect(f"{name}-barra", bx + 1, min(Y(v), Y(max(lo, 0))), ancho - 2, abs(Y(v) - Y(max(lo, 0))), col[j % 6])
                    if len(series) == 1 and len(cats) <= 10:
                        label(fmt(v, lang), bx - paso * 0.14, Y(v) - lab * 1.35 if v >= 0 else Y(v) + lab * 0.1, ancho + paso * 0.28, "center", "text", bold=True)
        else:
            for j, s in enumerate(series):
                pts = [(px + (i + 0.5) * paso, Y(v)) for i, v in enumerate(s["values"][:len(cats)])]
                norm = [z for p in pts for z in (round((p[0] - px) / pw * 1000, 2), round((p[1] - py) / ph * 1000, 2))]
                if len(pts) > 1:
                    c.add(f"{name}-linea", type="path", x=px, y=py, w=pw, h=ph, points=[min(1000, max(0, z)) for z in norm], stroke=col[j % 6], strokeWidth=3 * c.k)
                for a, b in pts if len(pts) <= 14 else pts[-1:]:
                    c.add(f"{name}-punto", type="ellipse", x=a - 4.5 * c.k, y=b - 4.5 * c.k, w=9 * c.k, h=9 * c.k, fill=col[j % 6], stroke=st.colors["background"], strokeWidth=max(1, 1.5 * c.k))
                if len(series) == 1:
                    label(fmt(s["values"][-1], lang), min(pts[-1][0] - 45 * c.k, px + pw - 90 * c.k), pts[-1][1] - lab * 2, 90 * c.k, "center", "text", bold=True)
    c.scene.natives.append({"kind": "chart", "x": x, "y": y, "w": w, "h": h, "data": {"kind": kind, "categories": cats, "series": series}, "size": lab, "layers": [ly["id"] for ly in c.layers[start:]]})


# ── los diseños ───────────────────────────────────────────────────────────────────────────────
def _legible(c: _Canvas, color: str, bg: str, minimo: float = 4.5) -> str:
    """El color pedido si se lee sobre `bg`; si no, el del texto."""
    v = c.st.colors.get(color, color)
    return v if contrast(v, bg) >= minimo else c.st.colors["text"]


def _bleed(c: _Canvas) -> dict:
    d = deep(c.st)
    c.scene.board["background"] = d["bg"]
    c.pie = d["soft"]
    return d


def _title(c: _Canvas, layout: str, s: dict) -> float:
    """Titular de una sección con contenido. Devuelve dónde empieza lo demás en un lienzo vertical."""
    x, y, w, h = c.slot(layout, "title")
    if c.tall:
        h = c.h * 0.16
        c.rect("margen", 0, 0, c.w, 12 * c.k, c.st.colors["primary"])
    else:
        c.rect("margen", 0, 0, 14 * c.k, c.h, c.st.colors["primary"])
    _, alto = c.text("titulo", x, y, w, h, s.get("title"), 42, small=24, role="heading", bold=True, lines=4 if c.tall else 2)
    return y + (alto or 0) + 40 * c.k


def _sube(y0: float, box: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    """El hueco de la retícula, estirado hacia arriba cuando el titular ocupa menos de lo previsto: el aire queda repartido y no en una franja vacía."""
    x, y, w, h = box
    arriba = max(min(y, y0), y - 60)
    return x, arriba, w, h + y - arriba


def _card(c: _Canvas, x, y, w, h, fill: str | None = None) -> str:
    fill = fill or c.st.colors["surface"]
    c.rect("tarjeta", x, y, w, h, fill, **({"radius": round(min(c.st.radius * 1.5, 14) * c.k, 1)} if c.st.radius else {}))
    return fill


def _hero(c: _Canvas, s: dict) -> None:
    if s.get("variant") == "section":
        return _divider(c, s)
    d = _bleed(c)
    _motif(c, d, str(s.get("title") or ""))
    x, y, w, h = c.slot("hero", "title")
    sx, sy, sw, sh = c.slot("hero", "subtitle")
    if c.tall:
        y, h, w, sw = c.h * 0.16, c.h * 0.34, c.w - 2 * c.m, c.w - 2 * c.m
        sh = c.h * 0.16
    else:
        w, sw = c.w * 0.66 - x, c.w * 0.6 - x
    c.rect("filete", x, y - 28 * c.k, 72 * c.k, 6 * c.k, d["mark"])
    _, alto = c.text("titulo", x, y, w, h, s.get("title"), 68, small=34, role="heading", color=d["ink"], bold=True, lines=5 if c.tall else 4)
    c.text("subtitulo", sx, y + alto + 22 * c.k, sw, sh, s.get("subtitle"), 26, small=18, color=d["soft"], lines=6 if c.tall else 3)


def _divider(c: _Canvas, s: dict) -> None:
    """Separador: panel del color del tema con el número de la parte y, al lado, de qué va."""
    d, col = deep(c.st), c.st.colors
    panel = d["bg"] if not c.st.dark else mix(col["background"], col["primary"], 0.3)
    pw, ph = (c.w, c.h * 0.34) if c.tall else (c.w * 0.32, c.h)
    c.rect("panel", 0, 0, pw, ph, panel)
    tinta = d["ink"]
    n = s.get("index")
    if n:
        c.text("numero", c.m, c.m, pw - 1.4 * c.m, ph * 0.5, f"{n:02d}", 150, small=80, role="heading", color=tinta if contrast(tinta, panel) >= 3 else col["text"], bold=True, lines=1)
    else:
        _disc(c, pw, ph, min(pw, ph) * 0.8, mix(panel, tinta, 0.14), 180, 270)
    x, w = (c.m, c.w - 2 * c.m) if c.tall else (pw + c.m, c.w - pw - 2 * c.m)
    y, h = (ph + 40 * c.k, c.h * 0.3) if c.tall else (c.h * 0.3, c.h * 0.32)
    c.scene.slots["title"] = (x, y, w, h)
    ly, alto = c.text("titulo", x, y, w, h, s.get("title"), 52, small=30, role="heading", bold=True, lines=4 if c.tall else 3, valign="top" if c.tall else "bottom")
    yy = (ly["y"] + ly["h"]) if ly else y
    c.rect("filete", x, yy + 18 * c.k, 72 * c.k, 6 * c.k, col["accent"])
    c.text("subtitulo", x, yy + 42 * c.k, w, c.h * 0.22, s.get("subtitle"), 24, small=17, color="muted", lines=4)


def _split(c: _Canvas, s: dict) -> None:
    y0 = _title(c, "split_50_50", s)
    (lx, ly, lw, lh), (rx, ry, rw, rh) = (_sube(y0, c.slot("split_50_50", q)) for q in ("left", "right"))
    if c.tall:
        alto = (c.h - c.m - y0 - 24 * c.k) / 2
        full = c.w - 2 * c.m
        lx, ly, lw, lh, rx, ry, rw, rh = lx, y0, full, alto, lx, y0 + alto + 24 * c.k, full, alto
    p, col = 32 * c.k, c.st.colors
    for lado, x, y, w, h, tono in (("izquierda", lx, ly, lw, lh, "primary"), ("derecha", rx, ry, rw, rh, "accent")):
        campo = "left" if lado == "izquierda" else "right"
        fondo = _card(c, x, y, w, h)
        c.rect("adorno", x, y, w, 5 * c.k, col[tono])
        yy = y + p
        if s.get(campo + "_title"):
            _, a = c.text("rotulo-" + lado, x + p, yy, w - 2 * p, 64 * c.k, s[campo + "_title"], 28, small=18, role="heading", color=_legible(c, tono, fondo), bold=True, lines=2)
            yy += a + 16 * c.k
        c.bullets(lado, x + p, yy, w - 2 * p, y + h - p * 0.7 - yy, s.get(campo) or [], 27)


def _kpis(c: _Canvas, s: dict) -> None:
    y0 = _title(c, "kpi_3col", s)
    ks = (s.get("kpis") or [])[:3]
    boxes = [c.slot("kpi_3col", f"kpi_{i}") for i in (1, 2, 3)]
    if c.tall:
        alto = (c.h - c.m - y0) / 3
        boxes = [(c.m, y0 + i * alto, c.w - 2 * c.m, alto - 24 * c.k) for i in range(3)]
    else:
        boxes = [(x, y - 0.5 * h / 5, w, h * 1.25) for x, y, w, h in boxes]
    fam, col, p = CLASS[c.st.fonts["heading"][1]], c.st.colors, 26 * c.k
    if not ks:
        return
    tam = min(fit(k["value"], b[2] - 2 * p, b[3] * 0.42, 88 * c.k, 28 * c.k, bold=True, font=fam, lineas=1)[1] for k, b in zip(ks, boxes, strict=False))      # las tres cifras, iguales
    for i, (k, (x, y, w, h)) in enumerate(zip(ks, boxes, strict=False)):
        fondo = _card(c, x, y, w, h)
        c.rect("adorno", x, y, w, 6 * c.k, col[("primary", "accent", "chart-3")[i]])
        _, a = c.text("cifra", x + p, y + p * 1.3, w - 2 * p, h * 0.46, k["value"], tam / c.k, small=tam / c.k * 0.9, role="heading", color=_legible(c, "primary", fondo, 3), bold=True, lines=1)
        _, b = c.text("rotulo", x + p, y + p * 1.3 + 14 * c.k + a, w - 2 * p, h * 0.3, k["label"], 25, small=15, lines=3)
        c.text("variacion", x + p, y + p * 1.3 + 26 * c.k + a + b, w - 2 * p, h - (2 * p + 26 * c.k + a + b), k.get("delta"), 21, small=13, color="muted", bold=True, lines=2)


def _comparison(c: _Canvas, s: dict) -> None:
    y0 = _title(c, "comparison_table", s)
    x, y, w, h = _sube(y0, c.slot("comparison_table", "table"))
    if c.tall:
        y, h = y0, c.h - c.m - y0 - 30 * c.k
    _table(c, "tabla", x, y, w, h, s.get("table") or {})


def _timeline(c: _Canvas, s: dict) -> None:
    y0 = _title(c, "timeline", s)
    x, y, w, h = _sube(y0, c.slot("timeline", "steps"))
    steps = (s.get("steps") or [])[:6]
    if not steps:
        return
    col, r = c.st.colors, 20 * c.k

    def nodo(cx, cy, i):
        c.add("hito", type="ellipse", x=cx - r, y=cy - r, w=2 * r, h=2 * r, fill=col["primary"], stroke=col["background"], strokeWidth=4 * c.k)
        c.text("orden", cx - r, cy - 11 * c.k, 2 * r, 24 * c.k, str(i), 18, small=14, color="on-primary", bold=True, align="center", lines=1)
    if c.tall:
        alto = (c.h - c.m - y0) / len(steps)
        c.line("linea", x + r, y0 + r, x + r, y0 + alto * (len(steps) - 1) + r, col["border"], max(3, 3 * c.k))
        for i, p in enumerate(steps):
            yy = y0 + i * alto
            nodo(x + r, yy + r, i + 1)
            _, a = c.text("cuando", x + 64 * c.k, yy, w - 64 * c.k, alto * 0.25, p.get("when"), 18, small=14, color="primary", bold=True, lines=1)
            _, b = c.text("paso", x + 64 * c.k, yy + a, w - 64 * c.k, alto * 0.38, p["title"], 24, small=16, role="heading", bold=True, lines=2)
            c.text("detalle", x + 64 * c.k, yy + a + b + 4 * c.k, w - 64 * c.k, alto * 0.34, p.get("text"), 18, small=13, color="muted", lines=3)
        return
    n = len(steps)
    hueco = 18 * c.k
    ancho = (w - hueco * (n - 1)) / n
    ly, p_ = y - 0.6 * GUTTER * c.k + r, 22 * c.k
    ty = ly + r + 18 * c.k
    fin = c.cell(0, 11, 1, 1)[1]
    fam, util = CLASS[c.st.fonts["heading"][1]], ancho - 2 * p_
    tam = min(fit(p["title"], util, 110 * c.k, 28 * c.k, 14 * c.k, bold=True, font=fam, lineas=4)[1] for p in steps) / c.k
    cuando = 36 * c.k if any(p.get("when") for p in steps) else 0
    det = [p for p in steps if p.get("text")]
    alto_t = max(fit(p["title"], util, 1e9, tam * c.k, tam * c.k, bold=True, font=fam, lineas=9)[2] for p in steps)
    libre = fin - ty - 2 * p_ - cuando - alto_t - 10 * c.k
    t2, alto_d = 0.0, 0.0
    if det:
        fb = CLASS[c.st.fonts["body"][1]]
        t2 = min(fit(p["text"], util, libre, 22 * c.k, 13 * c.k, font=fb, lineas=12)[1] for p in det)
        alto_d = max(fit(p["text"], util, 1e9, t2, t2, font=fb, lineas=99)[2] for p in det) + 10 * c.k
        t2 /= c.k
    alto_c = min(fin - ty, max(2 * p_ + cuando + alto_t + alto_d + 8 * c.k, 0.62 * (fin - ty)))
    baja = max(0.0, (fin - ty - alto_c) * 0.4)
    ly, ty = ly + baja, ty + baja
    c.line("linea", x + r, ly, x + w - ancho + r, ly, col["primary"], max(3, 3 * c.k))
    for i, p in enumerate(steps):
        xx = x + i * (ancho + hueco)
        fondo = _card(c, xx, ty, ancho, alto_c)
        nodo(xx + r, ly, i + 1)
        c.text("cuando", xx + p_, ty + p_, util, 30 * c.k, p.get("when"), 20, small=12, color=_legible(c, "primary", fondo), bold=True, lines=1)
        c.text("paso", xx + p_, ty + p_ + cuando, util, alto_t + 6 * c.k, p["title"], tam, small=tam, role="heading", bold=True, lines=9)
        if p.get("text"):
            c.text("detalle", xx + p_, ty + p_ + cuando + alto_t + 10 * c.k, util, max(libre, alto_d), p["text"], t2, small=t2, color="muted", lines=12)


def _data(c: _Canvas, s: dict, lang: str) -> None:
    y0 = _title(c, "data_story", s)
    (x, y, w, h), (px, py, pw, ph) = (_sube(y0, c.slot("data_story", q)) for q in ("chart", "points"))
    pts = s.get("points") or []
    if c.tall:
        w = c.w - 2 * c.m
        h = (c.h - c.m - y0) * (0.55 if pts else 0.85)
        y = y0
        px, py, pw, ph = x, y + h + 32 * c.k, w, c.h - c.m - y - h - 60 * c.k
    elif not pts:
        w = c.w - 2 * c.m
    _chart(c, "grafico", x, y, w - (0 if c.tall or not pts else 12 * c.k), h, s.get("chart") or {}, lang)
    if pts:
        p = 24 * c.k
        _card(c, px, py, pw, ph)
        c.rect("adorno", px, py, pw, 5 * c.k, c.st.colors["accent"])
        c.bullets("lectura", px + p, py + p * 1.2, pw - 1.7 * p, ph - 1.9 * p, pts, 25)


def _quote(c: _Canvas, s: dict) -> None:
    d = _bleed(c)
    x, y, w, h = c.slot("quote_full", "quote")
    ax, ay, aw, ah = c.slot("quote_full", "author")
    if c.tall:
        x = ax = c.m
        w = aw = c.w - 2 * c.m
        y, h = c.h * 0.2, c.h * 0.5
    u = (90 if c.tall else 74) * c.k                                        # comillas dibujadas: iguales en todos los formatos
    for i in (0, 1):
        ox = c.m * 0.9 + i * u * 1.05
        _poly(c, "adorno", [(ox, c.m + u), (ox, c.m + u * 0.35), (ox + u * 0.55, c.m - u * 0.15), (ox + u * 0.55, c.m + u * 0.12), (ox + u * 0.36, c.m + u * 0.4), (ox + u * 0.8, c.m + u * 0.4), (ox + u * 0.8, c.m + u)], d["tint2"])
    ly, alto = c.text("cita", x, y, w, h, f"«{s.get('quote', '')}»", 50, small=24, role="heading", color=d["ink"], lines=12 if c.tall else 6, valign="middle")
    top = ly["y"] if ly else y
    c.rect("filete", x, top + alto + 28 * c.k, 48 * c.k, 4 * c.k, d["mark"])
    c.text("autor", ax, top + alto + 46 * c.k, aw, max(ah, 40 * c.k), s.get("author") or s.get("title"), 22, small=16, color=d["soft"], lines=2)


def _cards(c: _Canvas, s: dict) -> None:
    """De 2 a 6 ideas del mismo rango. El icono solo aparece si lo hay para todas: una suelta sin él parecería un error."""
    y0 = _title(c, "cards", s)
    x, y, w, h = _sube(y0, c.slot("cards", "cards"))
    fs = (s.get("cards") or [])[:6]
    if not fs:
        return
    n = len(fs)
    cols = (1 if n <= 4 else 2) if c.tall else {1: 1, 2: 2, 3: 3, 4: 2, 5: 3, 6: 3}[n]
    filas = math.ceil(n / cols)
    if c.tall:
        y, h = y0, c.h - c.m - y0
    g, p, col = 22 * c.k, 28 * c.k, c.st.colors
    cw, ch = (w - g * (cols - 1)) / cols, (h - g * (filas - 1)) / filas
    if filas == 1 and not c.tall:
        ch = min(ch, 360 * c.k)
    usados: set[str] = set()
    iconos = []
    for f in fs:
        i = f["icon"] if f.get("icon") in ICONS else asset_kit.pick(f["title"], usados) or asset_kit.pick(f.get("text", ""), usados)
        iconos.append(i)
        usados.add(i or "")
    con = all(iconos)
    lado = (52 if filas == 1 else 40) * c.k
    al_lado = con and filas > 1                                            # tarjeta baja: el icono a la izquierda; alta: encima
    fam, fb = CLASS[c.st.fonts["heading"][1]], CLASS[c.st.fonts["body"][1]]
    ancho = cw - 2 * p - (lado + 18 * c.k if al_lado else 0)
    tam = min(fit(f["title"], ancho, 76 * c.k, 29 * c.k, 15 * c.k, bold=True, font=fam, lineas=2)[1] for f in fs)
    alto_t = max(fit(f["title"], ancho, 1e9, tam, tam, bold=True, font=fam, lineas=9)[2] for f in fs)
    arriba = p + (lado + 22 * c.k if con and not al_lado else 0 if con else 22 * c.k)
    libre = ch - arriba - alto_t - 8 * c.k - p * 0.8
    con_texto = [f for f in fs if f.get("text")]
    t2 = min((fit(f["text"], ancho, libre, 23 * c.k, 12.5 * c.k, font=fb, lineas=9)[1] for f in con_texto), default=0)
    if not c.tall:                                                          # la tarjeta mide lo que pide su texto, sin quedarse en una tira
        alto_x = max((fit(f["text"], ancho, 1e9, t2, t2, font=fb, lineas=99)[2] for f in con_texto), default=0)
        justa = min(ch, max(arriba + alto_t + 8 * c.k + alto_x + p * 1.2, ch * 0.7))
        y += (ch - justa) * filas * 0.35
        ch = justa
    for i, f in enumerate(fs):
        xx, yy = x + (i % cols) * (cw + g), y + (i // cols) * (ch + g)
        fondo = _card(c, xx, yy, cw, ch)
        tono = _legible(c, "primary", fondo, 3)
        if con:
            c.add("icono", type="icon", icon=iconos[i], x=xx + p, y=yy + p, w=lado, h=lado, stroke=tono, strokeWidth=round(max(1.5, 2.6 * c.k), 1))
        else:
            c.rect("adorno", xx + p, yy + p, 34 * c.k, 5 * c.k, col["primary"])
        tx = xx + p + (lado + 18 * c.k if al_lado else 0)
        c.text("ficha", tx, yy + arriba, ancho, alto_t + 6 * c.k, f["title"], tam / c.k, small=tam / c.k, role="heading", bold=True, lines=9)
        if f.get("text"):
            c.text("explicacion", tx, yy + arriba + alto_t + 8 * c.k, ancho, libre, f["text"], t2 / c.k, small=t2 / c.k, color="muted", lines=9)


def _agenda(c: _Canvas, s: dict) -> None:
    d, col = panel(c.st), c.st.colors
    pw, ph = (c.w, c.h * 0.26) if c.tall else (c.w * 0.36, c.h)
    c.rect("panel", 0, 0, pw, ph, d["bg"])
    _disc(c, pw, ph, min(pw, ph) * 0.55, d["tint"], 180, 270)
    c.scene.slots["title"] = (c.m, c.m, pw - 1.5 * c.m, ph - 2 * c.m)
    c.text("titulo", c.m, c.m, pw - 1.6 * c.m, ph * 0.5, s.get("title"), 44, small=24, role="heading", color=d["ink"], bold=True, lines=4)
    ps = [_clean(p) for p in s.get("points") or [] if str(p).strip()][:8]
    if not ps:
        return
    x, w = (c.m, c.w - 2 * c.m) if c.tall else (pw + c.m, c.w - pw - 2 * c.m)
    y, h = (ph + c.m * 0.7, c.h - ph - 1.5 * c.m) if c.tall else (c.m, c.h - 2 * c.m)
    c.scene.slots["points"] = (x, y, w, h)
    paso = min(h / len(ps), 104 * c.k)
    y += (h - paso * len(ps)) / 2 if not c.tall else 0
    nw = 74 * c.k
    t = min(fit(p, w - nw, paso * 0.7, 28 * c.k, 14 * c.k, font=CLASS[c.st.fonts["body"][1]], lineas=2)[1] for p in ps) / c.k
    for i, p in enumerate(ps):
        yy = y + i * paso
        if i:
            c.line("division", x, yy, x + w, yy, col["border"], max(1, c.k))
        c.text("orden", x, yy, nw, paso, f"{i + 1:02d}", min(30, paso / c.k * 0.42), small=16, role="heading", color="primary", bold=True, lines=1, valign="middle")
        c.text("puntos", x + nw, yy, w - nw, paso, p, t, small=t, lines=2, valign="middle")


# Diseños de siempre del entorno de Presentaciones que no están entre los nueve: misma retícula.
def _rows(c: _Canvas, name: str, x, y, w, h, items: list[str]) -> None:
    """Puntos como filas numeradas; en «Idea: explicación» la idea va en negrita y la explicación, debajo."""
    items = [_clean(i) for i in items if str(i).strip()][:8]
    if not items:
        return
    partes = [(a.strip(), b.strip()[:1].upper() + b.strip()[1:]) if 3 <= len(a) <= 48 and b else ("", i) for i in items for a, _, b in [i.partition(": ")]]
    if not all(a for a, _ in partes):
        partes = [("", i) for i in items]
    n, col = len(items), c.st.colors
    propio = c.own(name)
    d = 44 * c.k
    tx, tw = x + d + 20 * c.k, w - d - 20 * c.k
    fh, fb = (CLASS[c.st.fonts[propio.get("font", r)][1]] for r in ("heading", "body"))
    t = 30 * c.k * propio.get("scale", 1)
    low = 13 * c.k
    while True:
        tt = t * 1.02
        medidas = [((fit(a, tw, 1e9, tt, tt, bold=True, font=fh, lineas=9)[2] if a else 0), fit(b, tw, 1e9, t * (0.84 if a else 1), t * (0.84 if a else 1), font=fb, lineas=99)[2]) for a, b in partes]
        altos = [max(d, a + b + (4 * c.k if a else 0)) for a, b in medidas]
        if sum(altos) + 14 * c.k * n * propio.get("space", 1) <= h or t <= low:
            break
        t = max(low, t * 0.94)
    if sum(altos) > h * 1.02:
        c.scene.overflow.append(name)
    gap = min(52 * c.k * propio.get("space", 1), max(6 * c.k, (h - sum(altos)) / max(1, n)))
    yy = y
    for i, ((a, b), (ha, _), alto) in enumerate(zip(partes, medidas, altos, strict=True)):
        if i:
            c.line("division", x, yy - gap / 2, x + w, yy - gap / 2, col["border"], max(1, c.k))
        c.rect("adorno", x, yy, d, d, col["primary"], **({"radius": round(d * 0.2, 1)} if c.st.radius else {}))
        c.text("orden", x, yy + d * 0.5 - 12 * c.k, d, 26 * c.k, str(i + 1), 22, small=13, role="heading", color="on-primary", bold=True, align="center", lines=1)
        if a:
            c.text(name, tx, yy, tw, ha + 4 * c.k, a, tt / c.k, small=tt / c.k, role="heading", bold=True, lines=9)
            c.text(name, tx, yy + ha + 4 * c.k, tw, alto, b, t * 0.84 / c.k, small=t * 0.84 / c.k, color="muted", lines=99)
        else:
            c.text(name, tx, yy, tw, alto, b, t / c.k, small=t / c.k, lines=99, valign="middle" if alto <= d * 1.05 else "top")
        yy += alto + gap


def _bullets(c: _Canvas, s: dict) -> None:
    y0 = _title(c, "comparison_table", s)
    x, y, w, h = _sube(y0, c.slot("comparison_table", "table"))
    ps = s.get("points") or []
    if c.tall:
        _rows(c, "puntos", x, y0, w, c.h - c.m - y0, ps)
        return
    icono = asset_kit.pick(s.get("title") or "")
    if icono and len(ps) <= 5:                                              # panel lateral con el icono del tema del que habla
        px, _, pw, _ = c.cell(9, 0, 3, 1)
        d = deep(c.st)
        fondo = d["bg"] if not c.st.dark else mix(c.st.colors["background"], c.st.colors["primary"], 0.22)
        c.rect("panel", px + 10 * c.k, y, pw - 10 * c.k, h, fondo)
        lado = 124 * c.k
        c.add("adorno", type="icon", icon=icono, x=px + 10 * c.k + (pw - 10 * c.k - lado) / 2, y=y + (h - lado) / 2, w=lado, h=lado, stroke=d["ink"] if not c.st.dark else c.st.colors["primary"], strokeWidth=round(5 * c.k, 1))
        w = px - x - 26 * c.k
    _rows(c, "puntos", x, y, w, h, ps)


def _image(c: _Canvas, s: dict) -> None:
    y0 = _title(c, "comparison_table", s)
    ps = s.get("points") or []
    x, y, w, h = _sube(y0, c.slot("comparison_table", "table"))
    if c.tall:
        y, h = y0, c.h - c.m - y0
    if ps and not c.tall:                                                   # imagen a la derecha y las ideas a su lado
        _rows(c, "puntos", x, y, w * 0.48, h, ps)
        x, w = x + w * 0.52, w * 0.48
    if s.get("src"):
        c.add("imagen", type="image", src=s["src"], **contain(s["src"], x, y, w, h))


def contain(src: str, x, y, w, h) -> dict:
    """Caja centrada con la proporción de la imagen: nunca se recorta ni se deforma."""
    import base64
    import io

    from PIL import Image
    with Image.open(io.BytesIO(base64.b64decode(src.split(",", 1)[1]))) as im:
        iw, ih = im.size
    k = min(w / iw, h / ih)
    return {"x": x + (w - iw * k) / 2, "y": y + (h - ih * k) / 2, "w": iw * k, "h": ih * k}


def _on_background(st: Style, fondo: str, sangre: bool) -> Style:
    """El tema con otro fondo en UNA vista: la letra pasa a leerse encima. En una vista a sangre el fondo sale del color principal."""
    from app.environments.design_system import overlay
    lee = lambda c: c if contrast(c, fondo) >= 4.5 else readable_on(fondo)                    # noqa: E731
    if sangre and not st.dark:
        return overlay(st, {"primary": fondo, "on-primary": lee(st.colors["on-primary"])}, {})
    return overlay(st, {"background": fondo, "text": lee(st.colors["text"]), "primary": st.colors["primary"] if contrast(st.colors["primary"], fondo) >= 3 else lee(st.colors["text"])}, {})


_DRAW = {"cards": _cards, "agenda": _agenda, "hero": _hero, "split_50_50": _split, "kpi_3col": _kpis, "comparison_table": _comparison, "timeline": _timeline, "quote_full": _quote, "bullets": _bullets, "image": _image}


def compose(section: dict, st: Style, w: int = W, h: int = H, *, lang: str = "es", footer: str = "", page: str = "", logo: bool = True, id: str = "a1", name: str = "") -> Scene:
    lay = section.get("layout_id")
    look = section.get("look") or {}
    fondo = st.colors.get((look.get("slide") or {}).get("background"), (look.get("slide") or {}).get("background"))
    base = st
    if fondo:
        st = _on_background(st, fondo, lay in ("hero", "quote_full") and section.get("variant") != "section")
    c = _Canvas(st, int(w), int(h), look)
    c.scene.style = st if st is not base else None
    if lay == "data_story":
        _data(c, section, lang)
    elif lay in _DRAW:
        _DRAW[lay](c, section)
    else:
        raise ValueError(f"diseño desconocido «{lay}»")
    pie = " · ".join(x for x in ((section.get("source") or "") and _FUENTE.get(lang, _FUENTE["en"]) + ": " + section["source"], "" if lay == "agenda" else footer) if x)
    yy, t = c.h - c.m * 0.62, 13
    if pie:
        c.text("pie", c.m, yy, (c.w - 2 * c.m) * 0.8, c.m * 0.5, pie, t, small=11, color=c.pie, lines=1)
    if page and (lay != "hero" or section.get("variant") == "section"):       # la portada no se numera
        c.text("pagina", c.w - c.m - 90 * c.k, yy, 90 * c.k, c.m * 0.5, page, t, small=11, color=c.pie, align="right", lines=1)
    if logo and st.logo:
        lh = 32 * c.k
        box = contain(st.logo, c.w - c.m - lh * 5, c.m * 0.35, lh * 5, lh)
        c.add("logotipo", type="image", src=st.logo, **{**box, "x": c.w - c.m - box["w"]})
    c.scene.board |= {"id": id, "name": name or str(section.get("title") or "")[:60]}
    return c.scene


_FUENTE = {"es": "Fuente", "ca": "Font", "en": "Source", "de": "Quelle", "fr": "Source", "zh": "来源"}


def chart_board(chart: dict, st: Style, w: int = 800, h: int = 420, lang: str = "es") -> dict:
    """Solo el gráfico, como lienzo: la figura de una página web, de un PDF o de un cuaderno."""
    c = _Canvas(st, w, h)
    c.k = 1.0
    _chart(c, "g", 0, 8, w, h - 16, chart, lang)
    return {"id": "grafico", "name": "", "kind": "svg", "width": w, "height": h, "background": st.colors["background"], "layers": c.layers}


def table_board(header: list[str], rows: list[list[str]], st: Style, w: int = 800) -> dict:
    """Solo la tabla, como lienzo del alto que necesite."""
    c = _Canvas(st, w, 60 + 46 * (len(rows) + 1))
    c.k = 1.0
    _table(c, "t", 0, 8, w, c.h - 16, {"header": header, "rows": rows})
    return {"id": "tabla", "name": "", "kind": "svg", "width": w, "height": c.h, "background": st.colors["background"], "layers": c.layers}


def ink(scene: Scene) -> float:
    """Parte del lienzo cubierta por contenido (cajas reales de texto, tablas, gráficos e imágenes)."""
    b, cells = scene.board, 48
    grid = [[False] * cells for _ in range(cells)]
    natives = {i for n in scene.natives for i in n["layers"] if n["kind"] != "list"}
    boxes = [(n["x"], n["y"], n["w"], n["h"]) for n in scene.natives if n["kind"] != "list"]
    for ly in b["layers"]:
        if ly["id"] in natives or ly["name"] in ("division", "linea", *DECORADO):
            continue
        w = ly["w"]
        x = ly["x"]
        if ly["type"] == "text":
            w = max(_font(ly["fontSize"], ly.get("fontWeight") == "bold", ly.get("font", "sans"), t).getlength(t) for t in ly["text"].split("\n"))
            x += {"left": 0, "center": (ly["w"] - w) / 2, "right": ly["w"] - w}[ly.get("align", "left")]
        boxes.append((x, ly["y"], w, ly["h"]))
    for x, y, w, h in boxes:
        for j in range(max(0, int(y / b["height"] * cells)), min(cells, math.ceil((y + h) / b["height"] * cells))):
            for i in range(max(0, int(x / b["width"] * cells)), min(cells, math.ceil((x + w) / b["width"] * cells))):
                grid[j][i] = True
    return sum(map(sum, grid)) / cells ** 2


def badge_colors(st: Style) -> dict:
    return {"fill": st.colors["primary"], "color": readable_on(st.colors["primary"], st.colors["on-primary"])}
