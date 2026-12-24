"""report.py — Informe de Analíticas en PDF, Word y Excel (1.2).

Recibe el resumen ya calculado (`summary.build`) y lo maqueta; aquí no se lee ninguna base de datos. El informe lleva cifras, nombres de
modelos y de herramientas: nunca títulos ni texto de conversaciones. Los tres formatos salen de las mismas filas (`content`).
"""
from __future__ import annotations

import io
from datetime import datetime
from pathlib import Path

from app.metrics.report_texts import MONTHS, TEXTS

FORMATS = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}
INK, MUTED, LINE, BAD = "1F1F1F", "6B6B6B", "DEDEDE", "C7372F"
FONTS = Path(__file__).resolve().parents[1] / "artifacts" / "fonts"
CHART_W, CHART_H = 482, 124          # puntos; el mismo dibujo en PDF (vectorial) y en Word (imagen a 3x)
# (id, unidad, «mejor» si sube, baja o indiferente)
FIGURES = (("turns", "n", 0), ("success_pct", "%", 1), ("p50_ms", "ms", -1), ("tok_per_s", "tok/s", 1),
           ("tokens_out", "tokens", 0), ("tokens_in", "tokens", 0), ("ttft_p50_ms", "ms", -1), ("p95_ms", "ms", -1))


def _lang(lang: str) -> str:
    code = (lang or "").lower().split("-")[0]
    return code if code in TEXTS else "en"


def _num(v: float, decimals: int, lang: str) -> str:
    s = f"{v:,.{decimals}f}"
    if lang in ("en", "zh"):
        return s
    return s.replace(",", "\u00a0" if lang == "fr" else "\0").replace(".", ",").replace("\0", ".")


def value(v: float | None, unit: str, lang: str) -> str:
    if v is None:
        return "—"
    if unit == "ms":
        return f"{_num(v / 1000, 0 if v >= 10000 else 1, lang)} s" if v >= 1000 else f"{_num(v, 0, lang)} ms"
    if unit in ("%", "tok/s"):
        return f"{_num(v, 1 if v < 100 else 0, lang)} {unit}"
    return _num(v, 0, lang)


def change(now: float | None, before: float | None, unit: str) -> float | None:
    """Variación frente al periodo anterior: en puntos si ya es un porcentaje, en % si no. None sin base de comparación."""
    if now is None or before is None or (unit != "%" and not before):
        return None
    return round(now - before, 1) if unit == "%" else round(100 * (now - before) / before, 1)


def change_text(c: float | None, unit: str, lang: str) -> str:
    if c is None:
        return ""
    decimals = 1 if abs(c) < 10 else 0
    return f"{'+' if c > 0 else '−' if c < 0 else ''}{_num(abs(c), decimals, lang)} {TEXTS[lang]['points'] if unit == '%' else '%'}"


def day(ts: float, lang: str, *, year: bool = False, hour: bool = False) -> str:
    d = datetime.fromtimestamp(ts)
    if lang == "zh":
        s = (f"{d.year}年" if year else "") + f"{d.month}月{d.day}日"
    elif lang == "en":
        s = f"{MONTHS['en'][d.month - 1]} {d.day}" + (f", {d.year}" if year else "")
    else:
        s = f"{d.day}{'.' if lang == 'de' else ''} {MONTHS[lang][d.month - 1]}" + (f" {d.year}" if year else "")
    return f"{s}, {d:%H:%M}" if hour else s


def _tick(ts: float, bucket: str) -> str:
    d = datetime.fromtimestamp(ts)
    return f"{d:%H:%M}" if bucket == "hour" else f"{d.day}/{d.month}"


def _sec(ms: float | None) -> float | None:
    return None if ms is None else round(ms / 1000, 3)


def content(data: dict, lang: str, votes: dict | None = None) -> dict:
    """Todo el texto y los números del informe, ya en el idioma elegido."""
    lang = _lang(lang)
    tx, hourly = TEXTS[lang], data["bucket"] == "hour"
    tot, prev = data["totals"], data.get("previous") or {}
    figures = []
    for key, unit, better in FIGURES:
        c = change(tot[key], prev.get(key), unit)
        figures.append({"label": tx[key], "raw": tot[key], "before": prev.get(key), "unit": unit, "value": value(tot[key], unit, lang),
                        "change": change_text(c, unit, lang), "bad": bool(c and better and c * better <= -5)})
    models = [[m["model"], _num(m["calls"], 0, lang), _num(m["tokens_out"], 0, lang), value(m["tok_per_s"], "tok/s", lang),
               value(m["p50"], "ms", lang)] for m in data["models"]]
    tools = [[x["tool"], _num(x["calls"], 0, lang), _num(x["errors"], 0, lang), value(x["p50"], "ms", lang)] for x in data["tools"] if x["calls"]]
    notes = []
    if prev:
        notes.append(tx["compared"])
    if data.get("capped"):
        notes.append(tx["capped"])
    if votes and votes.get("n"):
        notes.append(tx["votes"].format(up=votes["up"], down=votes["down"]))
    return {
        "lang": lang, "tx": tx, "title": tx["title"], "figures": figures, "notes": notes,
        "period": f"{day(data['since'], lang, year=True, hour=hourly)} – {day(data['until'], lang, year=True, hour=hourly)}",
        "made": tx["made"].format(when=day(data["until"], lang, year=True, hour=True)),
        "series": data["series"], "bucket": data["bucket"], "active": tot["turns"] > 0, "errors": tot["errors"],
        "models": ([tx["model"], tx["calls"], tx["tokens_out"], tx["tok_per_s"], tx["p50_ms"]], models),
        "tools": ([tx["tool"], tx["uses"], tx["failed"], tx["p50_ms"]], tools),
        "raw_models": [[m["model"], m["calls"], m["tokens_out"], m["tok_per_s"], _sec(m["p50"])] for m in data["models"]],
        "raw_tools": [[x["tool"], x["calls"], x["errors"], _sec(x["p50"])] for x in data["tools"] if x["calls"]],
    }


def file_name(data: dict, fmt: str, lang: str) -> str:
    a, b = (datetime.fromtimestamp(data[k]) for k in ("since", "until"))
    return f"{TEXTS[_lang(lang)]['file']}_{a:%Y-%m-%d}_{b:%Y-%m-%d}.{fmt}"


def render(data: dict, fmt: str, lang: str, votes: dict | None = None) -> bytes:
    return {"pdf": _pdf, "docx": _docx, "xlsx": _xlsx}[fmt](content(data, lang, votes))


# ── Gráfico: una sola geometría para PDF y Word ────────────────────────────
def nice_max(v: float) -> int:
    if v <= 4:
        return 4
    p = 10 ** (len(str(int(v))) - 1)
    return next(int(k * p) for k in (1, 2, 3, 4, 5, 6, 8, 10, 20) if v <= k * p and k * p % 2 == 0)


def bars(series: list[dict], bucket: str, w: float = CHART_W, h: float = CHART_H) -> dict:
    """Rectángulos, líneas y rótulos con el origen abajo a la izquierda."""
    top, base, left = nice_max(max((p["turns"] for p in series), default=0)), 16, 26
    step = (w - left) / max(1, len(series))
    bw = min(26, step * .62)
    k = (h - base - 8) / top
    rects = []
    for i, p in enumerate(series):
        x, good = left + i * step + (step - bw) / 2, (p["turns"] - p["errors"]) * k
        if good:
            rects.append((x, base, bw, good, INK))
        if p["errors"]:
            rects.append((x, base + good + (1.2 if good else 0), bw, max(1.2, p["errors"] * k - 1.2), BAD))
    every = max(1, -(-len(series) // 10))
    return {"rects": rects, "lines": [(left, base + top * k * f, w) for f in (0, .5, 1)],
            "y": [(left - 6, base + top * k * f - 2.6, str(round(top * f))) for f in (0, .5, 1)],
            "x": [(left + (i + .5) * step, 2, _tick(p["t"], bucket)) for i, p in enumerate(series) if i % every == 0]}


def _chart_png(c: dict, scale: int = 3) -> bytes:
    from PIL import Image, ImageDraw, ImageFont
    g = bars(c["series"], c["bucket"])
    im = Image.new("RGB", (CHART_W * scale, CHART_H * scale), "white")
    d, font = ImageDraw.Draw(im), ImageFont.truetype(str(FONTS / "WorkSans-Regular.ttf"), 8 * scale)
    fy = lambda y: (CHART_H - y) * scale                                                                    # noqa: E731
    for x, y, x2 in g["lines"]:
        d.line((x * scale, fy(y), x2 * scale, fy(y)), fill=f"#{LINE}", width=2)
    for x, y, w, h, color in g["rects"]:
        d.rectangle((x * scale, fy(y + h), (x + w) * scale, fy(y)), fill=f"#{color}")
    for anchor, key in (("rs", "y"), ("ms", "x")):
        for x, y, s in g[key]:
            d.text((x * scale, fy(y)), s, font=font, fill=f"#{MUTED}", anchor=anchor)
    out = io.BytesIO()
    im.save(out, "PNG", dpi=(72 * scale, 72 * scale))
    return out.getvalue()


# ── PDF ────────────────────────────────────────────────────────────────────
def _pdf_fonts() -> tuple[str, str]:
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    names = "WorkSans-Regular", "WorkSans-Bold"
    for n in names:
        if n not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(n, str(FONTS / f"{n}.ttf")))
    pdfmetrics.registerFontFamily(names[0], normal=names[0], bold=names[1], italic=names[0], boldItalic=names[1])
    return names


def _pdf(c: dict) -> bytes:
    from xml.sax.saxutils import escape

    from reportlab.lib.colors import HexColor
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import CondPageBreak, Flowable, Paragraph, SimpleDocTemplate, Spacer, Table

    from app.docspec.pipeline.render import pdf_draw, pdf_fonts, pdf_runs, pdf_width
    regular, bold = _pdf_fonts()
    pdf_fonts(c["title"])                                       # registra la fuente china si el idioma la necesita
    ink, muted, line = (HexColor(f"#{x}") for x in (INK, MUTED, LINE))
    margin, width = (A4[0] - CHART_W) / 2, CHART_W

    def st(size, font=regular, color=ink, **kw):
        return ParagraphStyle(f"r{size}{font}", fontName=font, fontSize=size, leading=size * 1.35, textColor=color, **kw)

    def par(text, style):
        """Cada tramo con una fuente que lo sepa dibujar: un nombre de modelo puede traer cualquier carácter."""
        return Paragraph("".join(f'<font name="{f}">{escape(s)}</font>' for f, s in pdf_runs(str(text), style.fontName)), style)

    class Chart(Flowable):
        def wrap(self, *_):
            return CHART_W, CHART_H

        def draw(self):
            g, cv = bars(c["series"], c["bucket"]), self.canv
            cv.setLineWidth(.5)
            cv.setStrokeColor(line)
            for x, y, x2 in g["lines"]:
                cv.line(x, y, x2, y)
            for x, y, w, h, color in g["rects"]:
                cv.setFillColor(HexColor(f"#{color}"))
                cv.rect(x, y, w, h, stroke=0, fill=1)
            cv.setFillColor(muted)
            cv.setFont(regular, 7.5)
            for x, y, s in g["y"]:
                cv.drawRightString(x, y, s)
            for x, y, s in g["x"]:
                cv.drawCentredString(x, y, s)

    def heading(text):
        return [CondPageBreak(110), Spacer(1, 15), par(text, st(12, bold)), Spacer(1, 6)]

    def table(head, rows):
        right = 2                                                # TA_RIGHT
        cells = [[par(h, st(8, color=muted, alignment=right if j else 0)) for j, h in enumerate(head)]]
        cells += [[par(v, st(9, alignment=right if j else 0)) for j, v in enumerate(r)] for r in rows]
        rest = (width - 150) / (len(head) - 1)
        return Table(cells, colWidths=[150] + [rest] * (len(head) - 1), repeatRows=1, style=[
            ("LINEBELOW", (0, 0), (-1, -1), .5, line), ("LEFTPADDING", (0, 0), (0, -1), 0), ("RIGHTPADDING", (-1, 0), (-1, -1), 0),
            ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 4), ("VALIGN", (0, 0), (-1, -1), "MIDDLE")])

    def figure(f):
        color = HexColor(f"#{BAD}") if f["bad"] else muted
        return [par(f["label"], st(8, color=muted)), Spacer(1, 3), par(f["value"], st(17, bold)), par(f["change"] or " ", st(8, color=color))]

    def footer(cv, doc):
        cv.saveState()
        cv.setStrokeColor(line)
        cv.setLineWidth(.5)
        cv.line(margin, 44, margin + width, 44)
        cv.setFillColor(muted)
        pdf_draw(cv, margin, 31, c["tx"]["private"], regular, 7.5)
        n = str(doc.page)
        pdf_draw(cv, margin + width - pdf_width(n, regular, 7.5), 31, n, regular, 7.5)
        cv.restoreState()

    flow = [par(c["title"], st(22, bold)), Spacer(1, 5), par(c["period"], st(10.5)), par(c["made"], st(9, color=muted)), Spacer(1, 18)]
    figs = [figure(f) for f in c["figures"]]
    flow.append(Table([figs[:4], figs[4:]], colWidths=[width / 4] * 4, style=[
        ("LINEABOVE", (0, 0), (-1, -1), .5, line), ("LINEBELOW", (0, -1), (-1, -1), .5, line), ("LEFTPADDING", (0, 0), (0, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 10), ("BOTTOMPADDING", (0, 0), (-1, -1), 11), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    flow += [CondPageBreak(CHART_H + 90), *heading(c["tx"]["activity"])]
    if c["active"]:
        flow.append(Chart())
        if c["errors"]:
            flow.append(Paragraph("".join(f'<font name="{f}" color="#{col}">{escape(s)}</font>' for col, text in (
                (INK, "■ "), (MUTED, f"{c['tx']['ok']}\u00a0\u00a0\u00a0\u00a0 "), (BAD, "■ "), (MUTED, c["tx"]["failed"])) for f, s in pdf_runs(text, regular)), st(8)))
    else:
        flow.append(par(c["tx"]["empty"], st(9, color=muted)))
    for key in ("models", "tools"):
        head, rows = c[key]
        if rows:
            flow += [*heading(c["tx"][key]), table(head, rows)]
    if c["notes"]:
        flow += [Spacer(1, 12), *(par(n, st(8, color=muted)) for n in c["notes"])]
    out = io.BytesIO()
    SimpleDocTemplate(out, pagesize=A4, leftMargin=margin - 6, rightMargin=margin - 6, topMargin=44, bottomMargin=58, title=c["title"],
                      subject=c["period"], author="Andromeda", lang=c["lang"]).build(flow, onFirstPage=footer, onLaterPages=footer)
    return out.getvalue()


# ── Word ───────────────────────────────────────────────────────────────────
def _docx(c: dict) -> bytes:
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Mm, Pt, RGBColor

    from app.docspec.schema import xml_safe
    doc = Document()
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Mm(210), Mm(297)
    sec.left_margin = sec.right_margin = Mm(20)
    sec.top_margin = sec.bottom_margin = Mm(16)
    doc.core_properties.title, doc.core_properties.author, doc.core_properties.language = c["title"], "Andromeda", c["lang"]
    for name, size, before, after in (("Normal", 10, 0, 0), ("Title", 24, 0, 4), ("Heading 1", 13, 16, 5)):
        s = doc.styles[name]
        s.font.name, s.font.size, s.font.color.rgb = "Arial", Pt(size), RGBColor.from_string(INK)
        s.font.bold = name != "Normal"
        fonts = s.element.get_or_add_rPr().get_or_add_rFonts()
        for a in list(fonts.attrib):
            if a.endswith("Theme"):
                del fonts.attrib[a]
        for a in ("w:ascii", "w:hAnsi", "w:cs"):
            fonts.set(qn(a), "Arial")
        fonts.set(qn("w:eastAsia"), "Microsoft YaHei" if c["lang"] == "zh" else "Arial")
        s.paragraph_format.space_before, s.paragraph_format.space_after = Pt(before), Pt(after)
        if name == "Title":
            for b in s.element.pPr.findall(qn("w:pBdr")):
                s.element.pPr.remove(b)

    def write(p, text, size=10, color=INK, bold=None):
        r = p.add_run(xml_safe(str(text)))
        r.font.size, r.font.color.rgb, r.bold = Pt(size), RGBColor.from_string(color), bold
        return p

    def grid(rows, cols, widths):
        t = doc.add_table(rows=rows, cols=cols)
        t.autofit = False
        pr, b = t._tbl.tblPr, OxmlElement("w:tblBorders")
        for side in ("top", "bottom", "insideH"):
            e = OxmlElement(f"w:{side}")
            for k, v in (("val", "single"), ("sz", "4"), ("space", "0"), ("color", LINE)):
                e.set(qn(f"w:{k}"), v)
            b.append(e)
        pr.append(b)
        for col, w in zip(t.columns, widths, strict=True):
            col.width = Mm(w)
            for cell in col.cells:
                cell.width = Mm(w)
        return t

    def table(head, rows):
        t = grid(1 + len(rows), len(head), [58] + [112 / (len(head) - 1)] * (len(head) - 1))
        flag = OxmlElement("w:tblHeader")
        t.rows[0]._tr.get_or_add_trPr().append(flag)              # la cabecera se repite en cada página
        for i, row in enumerate([head, *rows]):
            t.rows[i]._tr.get_or_add_trPr().append(OxmlElement("w:cantSplit"))
            for cell, (j, v) in zip(t.rows[i].cells, enumerate(row), strict=True):
                p = write(cell.paragraphs[0], v, 9 if i else 8, INK if i else MUTED)
                p.paragraph_format.space_before = p.paragraph_format.space_after = Pt(3)
                p.alignment = WD_ALIGN_PARAGRAPH.RIGHT if j else WD_ALIGN_PARAGRAPH.LEFT

    doc.add_paragraph(c["title"], style="Title")
    write(doc.add_paragraph(), c["period"], 11)
    write(doc.add_paragraph(), c["made"], 9, MUTED).paragraph_format.space_after = Pt(14)
    t = grid(2, 4, [42.5] * 4)
    for i, f in enumerate(c["figures"]):
        cell = t.rows[i // 4].cells[i % 4]
        write(cell.paragraphs[0], f["label"], 8, MUTED).paragraph_format.space_before = Pt(7)
        write(cell.add_paragraph(), f["value"], 17, bold=True).paragraph_format.space_before = Pt(2)
        write(cell.add_paragraph(), f["change"], 8, BAD if f["bad"] else MUTED).paragraph_format.space_after = Pt(7)
    doc.add_paragraph(c["tx"]["activity"], style="Heading 1")
    if c["active"]:
        p = doc.add_paragraph()
        pic = p.add_run().add_picture(io.BytesIO(_chart_png(c)), width=Mm(168))
        pic._inline.docPr.set("descr", f"{c['tx']['activity']}: {c['figures'][0]['value']} {c['figures'][0]['label']}, {c['period']}")
        if c["errors"]:
            p.paragraph_format.keep_with_next = True
            p = doc.add_paragraph()
            for color, text in ((INK, "■ "), (MUTED, f"{c['tx']['ok']}\u00a0\u00a0\u00a0\u00a0 "), (BAD, "■ "), (MUTED, c["tx"]["failed"])):
                write(p, text, 8, color)
    else:
        write(doc.add_paragraph(), c["tx"]["empty"], 9, MUTED)
    for key in ("models", "tools"):
        if c[key][1]:
            doc.add_paragraph(c["tx"][key], style="Heading 1")
            table(*c[key])
    for i, n in enumerate(c["notes"]):
        write(doc.add_paragraph(), n, 8, MUTED).paragraph_format.space_before = Pt(0 if i else 16)
    write(sec.footer.paragraphs[0], c["tx"]["private"], 8, MUTED)
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


# ── Excel: números de verdad, no texto ─────────────────────────────────────
def _xlsx(c: dict) -> bytes:
    from openpyxl import Workbook
    from openpyxl.chart import BarChart, Reference
    from openpyxl.styles import Alignment, Border, Font, Side
    from openpyxl.utils import get_column_letter

    from app.docspec.schema import xml_safe
    tx, wb = c["tx"], Workbook()
    rule = Border(bottom=Side(style="thin", color=LINE))
    fmt = {"n": "#,##0", "tokens": "#,##0", "%": '0.0" %"', "ms": '#,##0.0" s"', "tok/s": '#,##0.0" tok/s"'}

    def real(v, unit):
        return _sec(v) if unit == "ms" else v

    def sheet(name, head, rows, formats, widths, top=1):
        ws = wb.create_sheet(name[:31])
        ws.sheet_view.showGridLines = False
        for i, row in enumerate([head, *rows], top):
            for j, v in enumerate(row, 1):
                cell = ws.cell(i, j)
                if isinstance(v, str):                            # «=…» en un nombre es texto, nunca una fórmula
                    cell.value, cell.data_type = xml_safe(v), "s"
                else:
                    cell.value = v
                cell.border = rule
                cell.font = Font(name="Arial", size=10, bold=i == top, color=INK)
                cell.alignment = Alignment(horizontal="left" if j == 1 else "right")
                f = formats(i - top - 1, j - 1) if i > top else None
                if f:
                    cell.number_format = f
        for j, w in enumerate(widths, 1):
            ws.column_dimensions[get_column_letter(j)].width = w
        ws.freeze_panes = ws.cell(top + 1, 1)
        ws.page_setup.orientation, ws.page_setup.paperSize, ws.page_setup.fitToHeight = "landscape", 9, 0      # A4, a lo ancho
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        return ws

    figs = c["figures"]
    ws = sheet(tx["summary"], [tx["metric"], tx["now"], tx["before"], tx["change"]],
               [[f["label"], real(f["raw"], f["unit"]), real(f["before"], f["unit"]), f["change"]] for f in figs],
               lambda i, j: fmt[figs[i]["unit"]] if j in (1, 2) else None, (34, 18, 18, 16), top=5)
    for i, (text, size, bold) in enumerate(((c["title"], 18, True), (c["period"], 11, False), (c["made"], 9, False)), 1):
        ws.cell(i, 1, text).font = Font(name="Arial", size=size, bold=bold, color=INK if size > 9 else MUTED)
    ws.row_dimensions[1].height = 27
    for i, n in enumerate([*c["notes"], tx["private"]]):
        ws.cell(7 + len(figs) + i, 1, n).font = Font(name="Arial", size=9, color=MUTED)

    ser, hourly = c["series"], c["bucket"] == "hour"
    ws = sheet(tx["activity"], [tx["date"], tx["ok"], tx["failed"], f"{tx['success_pct']} (%)", tx["p50_ms"], tx["tok_per_s"]],
               [[datetime.fromtimestamp(p["t"]), p["turns"] - p["errors"], p["errors"], p["success_pct"], real(p["p50_ms"], "ms"), p["tok_per_s"]]
                for p in ser],
               lambda _i, j: ("dd/mm/yyyy hh:mm" if hourly else "dd/mm/yyyy", fmt["n"], fmt["n"], fmt["%"], fmt["ms"], fmt["tok/s"])[j],
               (20, 14, 14, 14, 18, 16))
    if c["active"]:
        ch = BarChart()
        ch.type, ch.grouping, ch.overlap, ch.gapWidth, ch.title = "col", "stacked", 100, 60, tx["activity"]
        ch.add_data(Reference(ws, min_col=2, max_col=3, min_row=1, max_row=1 + len(ser)), titles_from_data=True)
        ch.set_categories(Reference(ws, min_col=1, min_row=2, max_row=1 + len(ser)))
        ch.width, ch.height, ch.legend.position = 22, 9, "b"
        ch.x_axis.delete = ch.y_axis.delete = False
        ch.x_axis.number_format, ch.y_axis.number_format = "hh:mm" if hourly else "d/m", "0"
        ch.y_axis.majorGridlines.spPr = _line_props(LINE)
        for s, color in zip(ch.series, (INK, BAD), strict=True):
            s.graphicalProperties.solidFill = color
        ws.add_chart(ch, "H2")

    def named(key, raw, units, widths):
        if c[key][1]:
            sheet(tx[key], c[key][0], raw, lambda _i, j: fmt[units[j - 1]] if j else None, widths)
    named("models", c["raw_models"], ("n", "n", "tok/s", "ms"), (38, 14, 18, 16, 18))
    named("tools", c["raw_tools"], ("n", "n", "ms"), (38, 14, 14, 18))
    wb.remove(wb.worksheets[0])
    wb.properties.title, wb.properties.creator = c["title"], "Andromeda"
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def _line_props(color: str):
    from openpyxl.chart.shapes import GraphicalProperties
    from openpyxl.drawing.line import LineProperties
    return GraphicalProperties(ln=LineProperties(solidFill=color, w=6350))
