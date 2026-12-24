"""render.py — renderizadores deterministas del guion validado (sin red, sin ejecutar nada del modelo)."""
from __future__ import annotations

import html
import re
from datetime import date, datetime
from pathlib import Path
from typing import Callable
from xml.sax.saxutils import escape as xml_escape

from app.docspec.schema import parse_number

ImageLoader = Callable[[str], bytes]     # ruta del guion → bytes (solo del proyecto); lanza ValueError si no se puede


def _flat(items, level=0):
    for it in items:
        yield level, it["text"]
        yield from _flat(it["items"], level + 1)


# ── md / html ───────────────────────────────────────────────────────────────
def _md_table(b) -> list[str]:
    esc = lambda c: str(c).replace("|", "\\|").replace("\n", " ")
    n = len(b["rows"][0]) if b["rows"] else len(b["header"])
    head = b["header"] or [""] * n
    sep = {"left": ":---", "right": "---:", "center": ":---:"}
    return ["| " + " | ".join(esc(h) for h in head) + " |", "| " + " | ".join(sep[a] for a in b["align"]) + " |",
            *("| " + " | ".join(esc(c) for c in r) + " |" for r in b["rows"])]


def _md_list(items, ordered, depth=0) -> list[str]:
    out = []
    for i, it in enumerate(items, 1):
        out.append("   " * depth + (f"{i}. " if ordered else "- ") + it["text"])
        out += _md_list(it["items"], ordered, depth + 1)
    return out


def render_md(spec) -> bytes:
    L = [f"# {spec['title']}", ""] if spec["title"] else []
    for b in spec["blocks"]:
        t = b["type"]
        if t == "heading":
            L += ["#" * b["level"] + " " + b["text"], ""]
        elif t == "paragraph":
            L += [b["text"], ""]
        elif t == "note":
            L += ["> " + b["text"].replace("\n", "\n> "), ""]
        elif t == "list":
            L += _md_list(b["items"], b["ordered"]) + [""]
        elif t == "table":
            L += _md_table(b) + [""]
        elif t == "image":
            L += [f"![{b['caption']}]({b['path']})", ""]
        elif t == "pagebreak":
            L += ["---", ""]
    return ("\n".join(L).rstrip() + "\n").encode("utf-8")


def _html_list(items, ordered) -> str:
    tag = "ol" if ordered else "ul"
    return f"<{tag}>" + "".join(f"<li>{html.escape(i['text'])}{_html_list(i['items'], ordered) if i['items'] else ''}</li>" for i in items) + f"</{tag}>"


def render_html(spec, images: ImageLoader | None = None) -> bytes:
    import base64
    P = []
    if spec["title"]:
        P.append(f"<h1>{html.escape(spec['title'])}</h1>")
    for b in spec["blocks"]:
        t = b["type"]
        if t == "heading":
            P.append(f"<h{b['level'] + 1}>{html.escape(b['text'])}</h{b['level'] + 1}>")
        elif t == "paragraph":
            P.append("<p>" + html.escape(b["text"]).replace("\n", "<br>") + "</p>")
        elif t == "note":
            P.append("<blockquote>" + html.escape(b["text"]) + "</blockquote>")
        elif t == "list":
            P.append(_html_list(b["items"], b["ordered"]))
        elif t == "table":
            th = "".join(f"<th>{html.escape(h)}</th>" for h in b["header"])
            body = "".join("<tr>" + "".join(f"<td style='text-align:{a}'>{html.escape(c)}</td>" for c, a in zip(r, b["align"], strict=True)) + "</tr>" for r in b["rows"])
            P.append(f"<table>{'<thead><tr>' + th + '</tr></thead>' if th else ''}<tbody>{body}</tbody></table>")
        elif t == "image" and images:
            data = images(b["path"])
            mime = "image/png" if b["path"].lower().endswith(".png") else "image/jpeg"
            P.append(f"<figure><img alt='{html.escape(b['caption'])}' src='data:{mime};base64,{base64.b64encode(data).decode()}'>"
                     f"<figcaption>{html.escape(b['caption'])}</figcaption></figure>")
        elif t == "pagebreak":
            P.append("<hr>")
    css = ("body{font-family:system-ui,sans-serif;max-width:48rem;margin:2rem auto;padding:0 1rem;line-height:1.55;color:#1b1d23}"
           "table{border-collapse:collapse;width:100%}td,th{border:1px solid #c9ced8;padding:.35rem .6rem}th{background:#eef1f7}"
           "img{max-width:100%}blockquote{border-left:4px solid #5b8def;margin:1rem 0;padding:.2rem 1rem;color:#444}")
    doc = (f"<!doctype html><html lang='{html.escape(spec['lang'])}'><head><meta charset='utf-8'>"
           "<meta name='viewport' content='width=device-width, initial-scale=1'>"          # AUD-FILES-06: sin él no es legible en móvil
           f"<meta http-equiv='Content-Security-Policy' content=\"default-src 'none'; img-src data:; style-src 'unsafe-inline'\">"
           f"<title>{html.escape(spec['title'] or 'Documento')}</title><style>{css}</style></head><body>{''.join(P)}</body></html>")
    return doc.encode("utf-8")


# ── docx ────────────────────────────────────────────────────────────────────
def render_docx(spec, images: ImageLoader | None = None) -> bytes:
    import io
    from docx import Document
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
    from docx.shared import Cm

    d = Document()
    if spec["title"]:
        d.core_properties.title = spec["title"]
        d.add_heading(spec["title"], 0)
    al = {"left": WD_ALIGN_PARAGRAPH.LEFT, "right": WD_ALIGN_PARAGRAPH.RIGHT, "center": WD_ALIGN_PARAGRAPH.CENTER}

    def lst(items, ordered, depth=0):
        base = "List Number" if ordered else "List Bullet"
        style = base if depth == 0 else f"{base} {min(depth + 1, 3)}"
        for it in items:
            d.add_paragraph(it["text"], style=style)
            lst(it["items"], ordered, depth + 1)

    for b in spec["blocks"]:
        t = b["type"]
        if t == "heading":
            d.add_heading(b["text"], b["level"])
        elif t == "paragraph":
            for i, line in enumerate(b["text"].split("\n\n")):
                d.add_paragraph(line)
        elif t == "note":
            p = d.add_paragraph(b["text"], style="Intense Quote")
        elif t == "list":
            lst(b["items"], b["ordered"])
        elif t == "table":
            n = len(b["align"])
            tb = d.add_table(rows=0, cols=n)
            tb.style = "Table Grid"
            tb.alignment = WD_TABLE_ALIGNMENT.CENTER
            if b["header"]:
                cells = tb.add_row().cells
                for c, h in zip(cells, b["header"], strict=True):
                    c.text = ""
                    r = c.paragraphs[0].add_run(h)
                    r.bold = True
                trpr = tb.rows[0]._tr.get_or_add_trPr()
                from docx.oxml import OxmlElement
                trpr.append(OxmlElement("w:tblHeader"))      # la cabecera se repite en cada página
            for row in b["rows"]:
                cells = tb.add_row().cells
                for c, v, a in zip(cells, row, b["align"], strict=True):
                    c.text = v
                    c.paragraphs[0].alignment = al[a]
            d.add_paragraph()
        elif t == "image":
            if images is None:
                raise ValueError("no hay acceso a imágenes")
            d.add_picture(io.BytesIO(images(b["path"])), width=Cm(15))
            if b["caption"]:
                d.add_paragraph(b["caption"], style="Caption")
        elif t == "pagebreak":
            d.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


# ── xlsx ────────────────────────────────────────────────────────────────────
def _cell_value(v, typ):
    """(valor, número de formato). Los textos que empiezan por = + - @ se guardan SIEMPRE como texto (nada se evalúa por accidente)."""
    if v is None or v == "":
        return None, None
    if typ in ("number", "integer", "percent"):
        n = parse_number(v)
        if n is None:
            raise ValueError(f"«{v}» no es un número válido (usa 1234.5 o 1.234,50)")
        if typ == "percent":
            return (n / 100 if isinstance(v, str) and str(v).strip().endswith("%") else n), "0.0%"
        return (int(round(n)) if typ == "integer" else n), ("0" if typ == "integer" else "#,##0.00")
    if typ == "boolean":
        s = str(v).strip().lower()
        if s in ("true", "1", "sí", "si", "yes", "verdadero"):
            return True, None
        if s in ("false", "0", "no", "falso"):
            return False, None
        raise ValueError(f"«{v}» no es booleano")
    if typ == "date":
        if isinstance(v, (date, datetime)):
            return v, "yyyy-mm-dd"
        s = str(v).strip()
        for f in ("%Y-%m-%d", "%d/%m/%Y"):
            try:
                return datetime.strptime(s, f), "yyyy-mm-dd"
            except ValueError:
                pass
        raise ValueError(f"«{v}» no es una fecha (usa AAAA-MM-DD)")
    return str(v), None


def render_xlsx(spec) -> bytes:
    import io
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    wb.remove(wb.active)
    for sh in spec["sheets"]:
        ws = wb.create_sheet(sh["name"])
        ws.append([c["name"] for c in sh["columns"]])
        for c in ws[1]:
            c.font, c.fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="2A334A")
        for r, row in enumerate(sh["rows"], 2):
            for j, (v, col) in enumerate(zip(row, sh["columns"], strict=True), 1):
                try:
                    val, fmt = _cell_value(v, col["type"])
                except ValueError as exc:
                    raise ValueError(f"hoja «{sh['name']}», fila {r - 1}, columna «{col['name']}»: {exc}") from None
                cell = ws.cell(row=r, column=j)
                if isinstance(val, str):
                    cell.value = val
                    cell.data_type = "s"                    # texto literal: «=1+1» no se evalúa
                else:
                    cell.value = val
                cell.number_format = col["format"] or fmt or "General"
                if col["type"] in ("number", "integer", "percent"):
                    cell.alignment = Alignment(horizontal="right")
        for f in sh["formulas"]:
            ws[f["cell"]] = f["formula"]
        ws.freeze_panes = "A2"
        for j, col in enumerate(sh["columns"], 1):
            ancho = max([len(col["name"])] + [len(str(r[j - 1])) for r in sh["rows"][:200]])
            ws.column_dimensions[get_column_letter(j)].width = min(max(10, ancho + 2), 60)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ── pptx ────────────────────────────────────────────────────────────────────
def render_pptx(spec) -> bytes:
    import tempfile
    from app.docspec.builder import build_pptx_slides
    slides = []
    for s in spec["slides"]:
        tabla = None
        if s["table"]:
            tabla = ([s["table"]["header"]] if s["table"]["header"] else []) + s["table"]["rows"]
        slides.append({"title": s["title"], "subtitle": s["subtitle"], "cover": s["cover"], "notes": s["notes"],
                       "bullets": list(_flat(s["bullets"])), "table": tabla})
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "x.pptx"
        build_pptx_slides(p, slides)
        return p.read_bytes()


# ── pdf ─────────────────────────────────────────────────────────────────────
def render_pdf(spec, images: ImageLoader | None = None) -> bytes:
    import io
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_LEFT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import cm
    from reportlab.platypus import Image, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    from app.docspec.builder import _pdf_font_names

    alltext = spec["title"] + " ".join(_texts(spec))
    normal, bold = _pdf_font_names(alltext)
    body = ParagraphStyle("b", fontName=normal, fontSize=10.5, leading=14.5, alignment=TA_LEFT)
    cell = ParagraphStyle("c", parent=body, fontSize=9, leading=11.5)
    cellh = ParagraphStyle("ch", parent=cell, fontName=bold)
    H = {1: ParagraphStyle("h1", parent=body, fontName=bold, fontSize=18, leading=23, spaceBefore=10, spaceAfter=6),
         2: ParagraphStyle("h2", parent=body, fontName=bold, fontSize=14.5, leading=19, spaceBefore=8, spaceAfter=5),
         3: ParagraphStyle("h3", parent=body, fontName=bold, fontSize=12, leading=16, spaceBefore=6, spaceAfter=4)}
    note = ParagraphStyle("n", parent=body, leftIndent=12, textColor=colors.HexColor("#444444"))
    esc = lambda t: xml_escape(t).replace("\n", "<br/>")
    W = A4[0] - 4 * cm
    S = []
    if spec["title"]:
        S.append(Paragraph(esc(spec["title"]), ParagraphStyle("t", parent=H[1], fontSize=24, leading=29, spaceAfter=12)))

    def lst(items, ordered, depth=0):
        st = ParagraphStyle(f"l{depth}", parent=body, leftIndent=18 + 16 * depth, bulletIndent=6 + 16 * depth)
        for i, it in enumerate(items, 1):
            S.append(Paragraph(esc(it["text"]), st, bulletText=f"{i}." if ordered else ("•" if depth == 0 else "–")))
            lst(it["items"], ordered, depth + 1)

    for b in spec["blocks"]:
        t = b["type"]
        if t == "heading":
            S.append(Paragraph(esc(b["text"]), H[b["level"]]))
        elif t == "paragraph":
            for chunk in b["text"].split("\n\n"):
                S.append(Paragraph(esc(chunk), body))
                S.append(Spacer(1, 5))
        elif t == "note":
            S.append(Paragraph(esc(b["text"]), note))
        elif t == "list":
            lst(b["items"], b["ordered"])
        elif t == "table":
            ncol = len(b["align"])
            ali = {"left": "LEFT", "right": "RIGHT", "center": "CENTER"}
            data = []
            if b["header"]:
                data.append([Paragraph(esc(h), cellh) for h in b["header"]])
            for r in b["rows"]:
                data.append([Paragraph(esc(c), ParagraphStyle(f"x{a}", parent=cell, alignment={"left": 0, "center": 1, "right": 2}[a])) for c, a in zip(r, b["align"], strict=True)])
            # anchos proporcionales al contenido: las tablas anchas ajustan texto en la celda en vez de salirse de la página
            lens = [max([len(str((b["header"] or [""] * ncol)[j]))] + [len(r[j]) for r in b["rows"][:100]]) + 3 for j in range(ncol)]
            tot = sum(lens)
            widths = [max(W * 0.06, W * l / tot) for l in lens]
            k = W / sum(widths)
            tb = Table(data, colWidths=[w * k for w in widths], repeatRows=1 if b["header"] else 0)
            tb.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#b8bfcc")), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e6eaf3" if b["header"] else "#ffffff"))]))
            S.append(tb)
            S.append(Spacer(1, 8))
        elif t == "image":
            if images is None:
                raise ValueError("no hay acceso a imágenes")
            im = Image(io.BytesIO(images(b["path"])))
            r = min(1.0, W / im.imageWidth, (A4[1] - 6 * cm) / im.imageHeight)
            im.drawWidth, im.drawHeight = im.imageWidth * r, im.imageHeight * r
            S.append(im)
            if b["caption"]:
                S.append(Paragraph(esc(b["caption"]), note))
        elif t == "pagebreak":
            S.append(PageBreak())
    if not S:
        S.append(Spacer(1, 1))
    buf = io.BytesIO()

    def footer(c, d):
        c.setFont(normal, 8)
        c.drawRightString(A4[0] - 2 * cm, 1.1 * cm, str(d.page))
    SimpleDocTemplate(buf, pagesize=A4, leftMargin=2 * cm, rightMargin=2 * cm, topMargin=2 * cm, bottomMargin=2 * cm,
                      title=spec["title"] or "Documento").build(S, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()


def _texts(spec):
    for b in spec.get("blocks", []):
        for k in ("text", "caption"):
            if b.get(k):
                yield b[k]
        for _, t in _flat(b.get("items", [])):
            yield t
        for r in b.get("rows", []):
            yield from r
        yield from b.get("header", [])


def render(spec, images: ImageLoader | None = None) -> bytes:
    f = spec["format"]
    if f == "md":
        return render_md(spec)
    if f == "html":
        return render_html(spec, images)
    if f == "docx":
        return render_docx(spec, images)
    if f == "pdf":
        return render_pdf(spec, images)
    if f == "xlsx":
        return render_xlsx(spec)
    return render_pptx(spec)
