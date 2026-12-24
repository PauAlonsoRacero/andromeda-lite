"""sheets_engine.py — lo que convierte una rejilla de celdas en un libro presentable: formatos de número, cabecera, paneles fijos, filtro,
escalas de color, barras de datos, iconos y gráficos nativos de Excel ligados a sus celdas.

Recibe la pestaña ya escrita por openpyxl y la viste; no calcula ni decide contenido. Los mismos datos (`chart_data`, `visual`) sirven para el
visor, así que lo que se ve en la app es lo que se abre en Excel."""
from __future__ import annotations

import re

from app.environments.color import hex6, mix, readable_on
from app.environments.design_system import Style, office_font

# Excel guarda los formatos en notación inglesa y los enseña con el separador de cada país
FORMATS = {"eur": "#,##0.00\\ €", "usd": "\"$\"#,##0.00", "gbp": "\"£\"#,##0.00", "chf": "\"CHF\"\\ #,##0.00", "int": "#,##0", "dec": "#,##0.00", "pct": "0.0%", "date": "yyyy-mm-dd"}
VISUAL_OPS = ("scale", "bar", "icons")
CHART_KINDS = ("bar", "line", "pie")
MAX_CHARTS = 8
BAR, SCALE = "#7aa7e8", "#8fc9a3"
_RANGE = re.compile(r"^([A-Z])([1-9]\d{0,3}):([A-Z])([1-9]\d{0,3})$")
_CELL = re.compile(r"^([A-Z]{1,2})([1-9]\d{0,3})$")


def box(rng) -> tuple[int, int, int, int]:
    """«A3:D9» → (fila1, col1, fila2, col2) base 1. ValueError si no lo es."""
    m = _RANGE.match(str(rng))
    if not m:
        raise ValueError(f"rango no válido «{rng}» (usa A3:D9)")
    c1, r1, c2, r2 = ord(m[1]) - 64, int(m[2]), ord(m[3]) - 64, int(m[4])
    if r2 < r1 or c2 < c1:
        raise ValueError(f"rango al revés «{rng}»")
    return r1, c1, r2, c2


def rng(b: tuple[int, int, int, int]) -> str:
    return f"{chr(64 + b[1])}{b[0]}:{chr(64 + b[3])}{b[2]}"


def validate(sheet: dict, where: str) -> None:
    """`freeze`, `filter` y `charts` de una pestaña. Se rechaza lo que no se reconoce."""
    n, filas = sheet["columns"], len(sheet["rows"])
    if "freeze" in sheet:
        f = sheet["freeze"]
        if not isinstance(f, dict) or set(f) - {"rows", "cols"} or any(isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= 20 for v in f.values()):
            raise ValueError(f"{where}.freeze: {{rows, cols}} entre 0 y 20")
    if "filter" in sheet:
        b = box(sheet["filter"])
        if b[3] > n:
            raise ValueError(f"{where}.filter: el rango se sale de la hoja")
    ch = sheet.get("charts", [])
    if not isinstance(ch, list) or len(ch) > MAX_CHARTS:
        raise ValueError(f"{where}.charts: como mucho {MAX_CHARTS} gráficos")
    for i, g in enumerate(ch):
        w = f"{where}.charts[{i}]"
        if not isinstance(g, dict) or set(g) - {"kind", "title", "range", "at"}:
            raise ValueError(f"{w}: campos permitidos: kind, title, range, at")
        if g.get("kind", "bar") not in CHART_KINDS:
            raise ValueError(f"{w}.kind: uno de {', '.join(CHART_KINDS)}")
        if not isinstance(g.get("title", ""), str) or len(g.get("title", "")) > 120:
            raise ValueError(f"{w}.title: texto de hasta 120 caracteres")
        b = box(g.get("range"))
        if b[2] == b[0] or b[3] == b[1] or b[3] > n or b[0] > filas:
            raise ValueError(f"{w}.range: una fila de cabecera, una columna de etiquetas y al menos una de números, dentro de la hoja")
        if "at" in g and not _CELL.match(str(g["at"])):
            raise ValueError(f"{w}.at: una celda, p. ej. H3")


def shift(sheet: dict, at: int, n: int = 1) -> dict:
    """`charts`, `filter` y `freeze` después de meter `n` filas antes de la fila `at` (base 1)."""
    def mover(r: str) -> str:
        a, c1, b, c2 = box(r)
        return rng((a + n * (a >= at), c1, b + n * (b >= at), c2))
    out = {}
    if sheet.get("charts"):
        out["charts"] = [{**g, "range": mover(g["range"])} for g in sheet["charts"]]
    if sheet.get("filter"):
        out["filter"] = mover(sheet["filter"])
    return out


# ── datos para el visor (y para comprobar) ──
def _num(v) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def chart_data(g: dict, values: list[list]) -> dict:
    """Gráfico de la pestaña con los números de ahora: {kind, title, categories, series}."""
    r1, c1, r2, c2 = box(g["range"])
    at = lambda r, c: values[r - 1][c - 1] if r <= len(values) and c <= len(values[r - 1]) else ""     # noqa: E731
    cols = range(c1 + 1, (c1 + 1 if g.get("kind") == "pie" else c2) + 1)
    return {"kind": g.get("kind", "bar"), "title": g.get("title", ""), "categories": [str(at(r, c1)) for r in range(r1 + 1, r2 + 1)],
            "series": [{"name": str(at(r1, c) or f"{chr(64 + c)}"), "values": [_num(at(r, c)) or 0.0 for r in range(r1 + 1, r2 + 1)]} for c in cols]}


def visual(rule: dict, cells: list[tuple[str, object]]) -> dict[str, dict]:
    """Escalas, barras e iconos de una regla: {«B4»: {bg, color} | {bar, bar_color} | {icon}}. Solo cuentan los números."""
    nums = [(ref, n) for ref, v in cells if (n := _num(v)) is not None]
    if not nums:
        return {}
    lo, hi = min(n for _, n in nums), max(n for _, n in nums)
    base = hex6((rule.get("style") or {}).get("bg"))
    out = {}
    for ref, n in nums:
        t = (n - lo) / (hi - lo) if hi > lo else 1.0
        if rule["op"] == "scale":
            bg = mix("#ffffff", base or SCALE, t)
            out[ref] = {"bg": bg, "color": readable_on(bg)}
        elif rule["op"] == "bar":                                        # como en Excel: desde cero si todo es positivo
            suelo = min(0.0, lo)
            out[ref] = {"bar": round((n - suelo) / (hi - suelo), 4) if hi > suelo else 1.0, "bar_color": base or BAR}
        else:
            out[ref] = {"icon": "down" if t < 0.33 else "mid" if t < 0.67 else "up"}
    return out


# ── libro ──
def _argb(h: str) -> str:
    return "FF" + h[1:].upper()


def number_format(col: dict | None) -> str | None:
    c = col or {}
    return FORMATS.get(c.get("format")) or {"date": FORMATS["date"], "percent": "0.00%"}.get(c.get("type"))


def visual_rule(rule: dict, st: Style | None):
    from openpyxl.formatting.rule import ColorScaleRule, DataBarRule, IconSetRule
    base = hex6((rule.get("style") or {}).get("bg"))
    if rule["op"] == "scale":
        return ColorScaleRule(start_type="min", start_color="FFFFFFFF", end_type="max", end_color=_argb(base or SCALE))
    if rule["op"] == "bar":
        return DataBarRule(start_type="num" if st is not None else "min", start_value=0 if st is not None else None, end_type="max", color=_argb(base or BAR), showValue=True)
    return IconSetRule("3Arrows", "percent", [0, 33, 67], showValue=True)


def _width(v, fmt: str | None) -> float:
    if isinstance(v, bool) or v in (None, ""):
        return 0
    if isinstance(v, str) and v.startswith("="):
        return 11
    if isinstance(v, (int, float)):
        return len(f"{v:,.2f}" if fmt and "0.00" in fmt else f"{v:,.6g}") + (2 if fmt and ("€" in fmt or "CHF" in fmt) else 0)
    return max((len(x) + sum(ord(c) > 0x2E80 for c in x) for x in str(v).split("\n")), default=0)


def _chart(ws, g: dict, st: Style | None, i: int) -> None:
    from openpyxl.chart import BarChart, DoughnutChart, LineChart, Reference
    from openpyxl.chart.label import DataLabelList
    from openpyxl.chart.shapes import GraphicalProperties
    from openpyxl.chart.text import RichText
    from openpyxl.drawing.line import LineProperties
    from openpyxl.drawing.text import CharacterProperties, Font, Paragraph, ParagraphProperties
    r1, c1, r2, c2 = box(g["range"])
    tipo = g.get("kind", "bar")
    colores = [c[1:].upper() for c in (st.charts() if st else ["#2f6fde", "#e08a1e", "#2a9d8f", "#c44536", "#7b5ea7", "#6b7280"])]
    tinta = (st.colors["text"] if st else "#333333")[1:].upper()
    linea = (st.colors["border"] if st else "#d9d9d9")[1:].upper()
    c = {"bar": BarChart, "line": LineChart, "pie": DoughnutChart}[tipo]()
    if tipo == "pie":
        c2 = c1 + 1
        c.holeSize = 58
    c.add_data(Reference(ws, min_col=c1 + 1, max_col=c2, min_row=r1, max_row=r2), titles_from_data=True)
    c.set_categories(Reference(ws, min_col=c1, min_row=r1 + 1, max_row=r2))
    car = lambda pt, b=False: CharacterProperties(sz=pt * 100, b=b, solidFill=tinta, latin=Font(typeface=office_font(st, "body") if st else "Calibri"))     # noqa: E731
    texto = lambda pt: RichText(p=[Paragraph(pPr=ParagraphProperties(defRPr=car(pt)), endParaRPr=car(pt))])                                              # noqa: E731
    if g.get("title"):
        c.title = g["title"]
        for p in c.title.tx.rich.p:
            p.pPr = ParagraphProperties(defRPr=car(12, True))
            for r in p.r:
                r.rPr = car(12, True)
        c.title.overlay = False
    c.width, c.height, c.style = 17, 9, 2
    c.graphical_properties = GraphicalProperties(noFill=True, ln=LineProperties(noFill=True))
    if tipo == "pie":
        from openpyxl.chart.series import DataPoint
        c.series[0].dPt = [DataPoint(idx=k, spPr=GraphicalProperties(solidFill=colores[k % 6])) for k in range(r2 - r1)]
        c.dataLabels = DataLabelList(showPercent=True, showVal=False, showSerName=False, showCatName=False, showLegendKey=False)
        c.dataLabels.txPr = RichText(p=[Paragraph(pPr=ParagraphProperties(defRPr=CharacterProperties(sz=900, solidFill="FFFFFF")), endParaRPr=CharacterProperties(sz=900))])
        c.legend.position, c.legend.txPr = "r", texto(9)
    else:
        for k, s in enumerate(c.series):
            col = colores[k % 6]
            s.graphicalProperties = GraphicalProperties(ln=LineProperties(solidFill=col, w=28575)) if tipo == "line" else GraphicalProperties(solidFill=col)
            if tipo == "line":
                s.smooth = False
                s.marker.symbol, s.marker.size = "circle", 6
                s.marker.graphicalProperties = GraphicalProperties(solidFill=col, ln=LineProperties(noFill=True))
        if tipo == "bar":
            c.gapWidth = 60
        for eje in (c.x_axis, c.y_axis):
            eje.delete, eje.txPr, eje.title = False, texto(9), None      # openpyxl los deja ocultos en Excel si no se dice
            eje.majorTickMark = "none"
        c.x_axis.tickLblPos = "low"
        c.x_axis.graphicalProperties = GraphicalProperties(ln=LineProperties(solidFill=linea))
        c.y_axis.graphicalProperties = GraphicalProperties(ln=LineProperties(noFill=True))
        c.y_axis.majorGridlines.spPr = GraphicalProperties(ln=LineProperties(solidFill=linea, w=6350))
        c.y_axis.number_format = "General"
        if len(c.series) > 1:
            c.legend.position, c.legend.txPr = "t", texto(9)
        else:
            c.legend = None
    ws.add_chart(c, g.get("at") or f"{chr(64 + min(25, c2 + 2))}{r1 + i * 19}")


def dress(ws, sheet: dict, st: Style | None) -> None:
    """Viste una pestaña de openpyxl ya rellena. Sin estilo y sin opciones no cambia nada: las hojas de siempre salen como siempre."""
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.worksheet.properties import PageSetupProperties
    defs, hr = sheet.get("cols") or [], sheet.get("header_rows", 0)
    for j, d in enumerate(defs, start=1):
        if (f := number_format(d)):
            for (fila,) in ws.iter_rows(min_row=hr + 1, max_row=ws.max_row, min_col=j, max_col=j):
                if fila.value is not None:
                    fila.number_format = f
    if st is not None:
        c = st.colors
        cuerpo, titulo = office_font(st, "body"), office_font(st, "heading")
        ultima = max((k for k, v in enumerate(sheet["rows"][hr - 1], 1) if v not in (None, "")), default=0) if 0 < hr <= len(sheet["rows"]) else 0
        fondo = PatternFill("solid", start_color=_argb(c["primary"]), end_color=_argb(c["primary"]))
        raya = Border(bottom=Side(style="hair", color=_argb(c["border"] if not st.dark else "#c9ced6")))
        # La cuadrícula de Excel es blanca también con un tema oscuro: ahí el texto va en tinta oscura
        tinta = _argb(c["text"] if not st.dark else "#1f2430")
        filas = sheet["rows"]
        suelto = not hr and len(filas) > 1 and not any(v not in (None, "") for v in filas[1])     # título, hueco y texto: sin tabla
        for fila in ws.iter_rows():
            for x in fila:
                if x.value is None and not (x.row == hr and x.column <= ultima):
                    continue
                if x.row == hr and x.column <= ultima:
                    x.fill, x.font = fondo, Font(name=cuerpo, bold=True, size=11, color=_argb(c["on-primary"]))
                    num = x.column <= len(defs) and defs[x.column - 1].get("type") in ("number", "percent") or x.column <= len(defs) and defs[x.column - 1].get("format") in ("eur", "usd", "gbp", "chf", "int", "dec", "pct")
                    x.alignment = Alignment(horizontal="right" if num else "left", vertical="center", wrap_text=True)
                elif x.row < hr or (suelto and x.row == 1):
                    x.font = Font(name=titulo, bold=x.row == 1, size=16 if x.row == 1 else 11, color=tinta)
                else:
                    x.font = Font(name=cuerpo, size=11, color=tinta)
                    if hr and x.column <= ultima:
                        x.border = raya
        if hr:
            ws.row_dimensions[hr].height = 24
        ws.sheet_view.showGridLines = False
        ws.sheet_properties.tabColor = c["primary"][1:].upper()
        ws.page_setup.orientation, ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = "landscape", 1, 0
        ws.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
        if hr:
            ws.print_title_rows = f"{hr}:{hr}"
    if st is not None or any((d or {}).get("format") for d in defs):
        for j in range(1, sheet["columns"] + 1):
            f = number_format(defs[j - 1]) if j <= len(defs) else None
            ancho = max((_width(r[j - 1], f) for k, r in enumerate(sheet["rows"], 1) if j <= len(r) and not (hr > 1 and k < hr)), default=0)
            if ancho:
                ws.column_dimensions[chr(64 + j)].width = min(48, max(10, ancho + 3))
                if ancho > 46:
                    for (x,) in ws.iter_rows(min_row=hr + 1, max_row=ws.max_row, min_col=j, max_col=j):
                        x.alignment = Alignment(wrap_text=True, vertical="top")
    if (f := sheet.get("freeze")) and (f.get("rows") or f.get("cols")):
        ws.freeze_panes = f"{chr(65 + f.get('cols', 0))}{f.get('rows', 0) + 1}"
    if sheet.get("filter"):
        ws.auto_filter.ref = sheet["filter"]
    for i, g in enumerate(sheet.get("charts") or []):
        _chart(ws, g, st, i)

