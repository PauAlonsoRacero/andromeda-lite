"""core/docgen/render.py — render determinista de DocSpec/SheetSpec/SlideSpec a .docx, .pdf, .xlsx y .pptx (P26).

Seguridad: sin macros (formatos sin «m»), las fórmulas solo existen si el spec las DECLARA ({"formula": "=SUM(B2:B9)"});
un texto que empiece por = + - @ (posible inyección de fórmulas desde datos externos) se guarda como texto literal.
Imágenes: solo rutas locales que ya existen; en el PDF las líneas largas se AJUSTAN (Paragraph), nunca se cortan.
"""
from __future__ import annotations

import re
from pathlib import Path

_FORMULA_PELIGROSA = re.compile(r"^[=+\-@\t\r]")
_FORMULA_OK = re.compile(r"^=(SUM|SUMA|AVERAGE|PROMEDIO|MIN|MAX|COUNT|CONTAR|ROUND|REDONDEAR|IF|SI)\([A-Z]{1,3}\d{1,6}(:[A-Z]{1,3}\d{1,6})?\)$",
                         re.I)
_FN_EN = {"SUMA": "SUM", "PROMEDIO": "AVERAGE", "CONTAR": "COUNT", "REDONDEAR": "ROUND", "SI": "IF"}



def chart_rows(chart: dict) -> tuple[list, list]:
    """(cabecera, filas) de los datos de un gráfico."""
    ser = chart.get("series") or []
    return ["", *[str(s.get("name", "")) for s in ser]], [[str(c), *[(f"{s['values'][i]:g}" if i < len(s.get("values") or []) else "") for s in ser]] for i, c in enumerate(chart.get("categories") or [])]


def printable_blocks(spec, keep: tuple[str, ...] = ()):
    """Expandir referencias sin modificar el documento ni depender del soporte del lector. Lo que quien dibuja no sabe hacer (`keep` dice lo que
    sí) sale como su equivalente en texto: una nota, como párrafo; un gráfico, como la tabla de sus datos."""
    blocks = spec["blocks"]
    refs = {}
    notes = [b for b in blocks if b["type"] == "footnote"]
    for i, note in enumerate(notes, 1):
        if note.get("source"):
            refs.setdefault(note["source"], []).append(str(i))
    number = 0
    for b in blocks:
        if b["type"] in keep:
            yield b
        elif b["type"] == "callout":
            yield {"type": "paragraph", "text": b.get("text", "")}
        elif b["type"] == "chart":
            if b.get("text"):
                yield {"type": "paragraph", "text": f"**{b['text']}**"}
            head, rows = chart_rows(b.get("chart") or {})
            yield {"type": "table", "header": head, "rows": rows}
        elif b["type"] == "toc":
            yield {"type": "list", "ordered": True,
                   "items": [h.get("text", "") for h in blocks if h["type"] == "heading"]}
        elif b["type"] == "footnote":
            number += 1
            yield {"type": "paragraph", "text": f"[{number}] {b.get('text', '')}"}
        else:
            yield b
            if b.get("id") in refs:
                yield {"type": "paragraph", "text": "[" + ", ".join(refs[b["id"]]) + "]"}


def _asset_inside(base: Path, rel: str) -> Path | None:
    """Imagen de un documento SOLO dentro de `base` (ni «..» ni rutas absolutas: contenido no confiable)."""
    if not rel or Path(rel).is_absolute() or ".." in Path(rel).parts:
        return None
    f = Path(base) / rel
    try:
        f.resolve().relative_to(Path(base).resolve())
    except ValueError:
        return None
    return f


def item_text(it: dict) -> str:
    """Texto de un elemento de lista objeto; los de una lista de tareas ({text, checked}) llevan su casilla [x] / [ ]."""
    txt = str(it.get("text", ""))
    return (("[x] " if it.get("checked") else "[ ] ") + txt) if "checked" in it else txt

_ENLACE = re.compile(r"\[([^\]]{1,500}+)\]\(((?:https?://|mailto:)[^)\s]{1,2000}+)\)", re.I)
_EN_LINEA = re.compile(r"(\*\*[^*]+\*\*|\*[^*]+\*|`[^`]+`|\[[^\]]{1,500}+\]\((?:https?://|mailto:)[^)\s]{1,2000}+\))", re.I)


def _docx_enlace(par, texto: str, url: str) -> None:
    """Hipervínculo real de Word (http, https o mailto; cualquier otro esquema se queda como texto)."""
    from docx.opc.constants import RELATIONSHIP_TYPE
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import RGBColor
    run = par.add_run(texto)
    run.font.underline = True
    run.font.color.rgb = RGBColor(0x1C, 0x5F, 0xC7)
    h = OxmlElement("w:hyperlink")
    h.set(qn("r:id"), par.part.relate_to(url, RELATIONSHIP_TYPE.HYPERLINK, is_external=True))
    run._r.addprevious(h)
    h.append(run._r)


def _inline_runs(par, text: str, *, bold: bool = False) -> None:
    """**negrita**, *cursiva*, `código` y [enlaces](https://…) en línea para python-docx (lo mismo que se ve en el editor)."""
    for parte in _EN_LINEA.split(text or ""):
        if not parte:
            continue
        m = _ENLACE.fullmatch(parte)
        if m:
            _docx_enlace(par, m.group(1), m.group(2))
            continue
        if parte.startswith("**") and parte.endswith("**") and len(parte) > 4:
            r = par.add_run(parte[2:-2])
            r.bold = True
        elif parte.startswith("*") and parte.endswith("*") and len(parte) > 2:
            r = par.add_run(parte[1:-1])
            r.italic = True
        elif parte.startswith("`") and parte.endswith("`") and len(parte) > 2:
            r = par.add_run(parte[1:-1])
            r.font.name = "Courier New"
        else:
            r = par.add_run(parte)
        if bold:
            r.bold = True


def _inline_runs_ret(par, text: str):
    _inline_runs(par, text)
    return par


def _numeracion_nueva(doc, par) -> int | None:
    """Cada lista numerada empieza en 1: sin esto Word sigue contando desde la lista anterior. Devuelve el id de numeración nuevo."""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    try:
        ppr = par.style.element.pPr
        num = doc.part.numbering_part.element
        abstracto = num.num_having_numId(ppr.numPr.numId.val).abstractNumId.val
    except (AttributeError, KeyError, NotImplementedError):
        return None
    nuevo = num.add_num(abstracto)
    o = nuevo.add_lvlOverride(ilvl=0)
    e = OxmlElement("w:startOverride")
    e.set(qn("w:val"), "1")
    o.append(e)
    return nuevo.numId


def render_docx(spec: dict, path: Path, *, base_dir: Path | None = None, draw_block=None, finish=None) -> None:
    """`draw_block(doc, bloque) -> bool` dibuja los bloques que este módulo no sabe (nota, gráfico) y `finish(doc)` da el acabado del tema: los pone
    `environments/docs_engine.py`, porque este paquete no conoce los entornos."""
    from docx import Document
    from docx.enum.text import WD_BREAK
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from app.docspec.pipeline.schemas import DOC_FONTS
    doc = Document()
    for key, styles in (("font_body", ["Normal"]), ("font_headings", ["Title", "Heading 1", "Heading 2", "Heading 3"])):
        family = spec.get(key)
        if family in DOC_FONTS and family != "system":
            for style in styles:
                font = doc.styles[style].font
                font.name = family
                # Word gives theme references precedence over explicit names.
                fonts = doc.styles[style].element.rPr.rFonts
                for attr in ("asciiTheme", "hAnsiTheme"):
                    fonts.attrib.pop(qn("w:" + attr), None)
    doc.core_properties.title = spec.get("title", "")
    if spec.get("lang"):
        doc.core_properties.language = spec["lang"]
    from docx.shared import RGBColor
    th = spec.get("theme") or {}                              # ART2-016: tema (primary → títulos, text → párrafos)

    def _tint(par, key):
        if th.get(key):
            for r in par.runs:
                r.font.color.rgb = RGBColor.from_string(th[key].lstrip("#").upper())
        return par
    if spec.get("show_title", True):
        _tint(doc.add_heading(spec.get("title", ""), level=0), "primary")
    for b in printable_blocks(spec, draw_block.blocks if draw_block else ()):
        t = b["type"]
        if draw_block and t in draw_block.blocks:
            draw_block(doc, b)
            continue
        if t == "heading":
            _tint(doc.add_heading(b.get("text", ""), level=b.get("level", 1)), "primary")
        elif t == "paragraph":
            _tint(_inline_runs_ret(doc.add_paragraph(), b.get("text", "")), "text")
        elif t == "code":
            p = doc.add_paragraph()
            r = p.add_run(b.get("text", ""))
            r.font.name = "Courier New"
        elif t == "list":
            numeros: dict[str, int | None] = {}
            for it in b.get("items", []):
                texto, nivel = (it, 0) if isinstance(it, str) else (item_text(it), int(it.get("level", 0)))
                base = "List Number" if b.get("ordered") else "List Bullet"
                try:
                    p = doc.add_paragraph(style=base + (f" {nivel + 1}" if nivel else ""))
                except KeyError:
                    p = doc.add_paragraph(style=base)
                _inline_runs(p, texto)
                if b.get("ordered"):
                    if p.style.name not in numeros:
                        numeros[p.style.name] = _numeracion_nueva(doc, p)
                    if numeros[p.style.name] is not None:
                        np = p._p.get_or_add_pPr().get_or_add_numPr()                # noqa: SLF001
                        np.get_or_add_ilvl().val, np.get_or_add_numId().val = 0, numeros[p.style.name]
        elif t == "table":
            header, rows = b.get("header") or [], b.get("rows") or []
            ncol = max([len(header)] + [len(r) for r in rows] or [1])
            tab = doc.add_table(rows=0, cols=ncol)
            tab.style = "Table Grid"
            if header:
                cells = tab.add_row().cells
                for i, h in enumerate(header):
                    _inline_runs(cells[i].paragraphs[0], str(h), bold=True)
            for row in rows:
                cells = tab.add_row().cells
                for i, v in enumerate(row[:ncol]):
                    _inline_runs(cells[i].paragraphs[0], "" if v is None else str(v))
        elif t == "image":
            p = _asset_inside(base_dir or path.parent, str(b.get("path", "")))
            if p is not None and p.is_file() and p.suffix.lower() in (".png", ".jpg", ".jpeg", ".gif", ".bmp"):
                pic = doc.add_picture(str(p))
                sec = doc.sections[-1]                         # una foto grande se salía de la página: se reduce a la zona de texto
                ancho, alto = sec.page_width - sec.left_margin - sec.right_margin, sec.page_height - sec.top_margin - sec.bottom_margin
                k = min(1.0, ancho / pic.width, alto * 0.9 / pic.height)
                if k < 1:
                    pic.width, pic.height = int(pic.width * k), int(pic.height * k)
                if b.get("alt"):
                    doc.inline_shapes[-1]._inline.docPr.set("descr", b["alt"][:300])
        elif t == "page_break":
            doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
    if spec.get("page_numbers", True):                       # número de página en el pie
        p = doc.sections[0].footer.paragraphs[0]
        run = p.add_run()
        for tag, txt in (("begin", None), (None, "PAGE"), ("end", None)):
            if tag:
                e = OxmlElement("w:fldChar")
                e.set(qn("w:fldCharType"), tag)
            else:
                e = OxmlElement("w:instrText")
                e.text = txt
            run._r.append(e)
    if finish:
        finish(doc)
    doc.save(str(path))


def _celda(v):
    """Valor de celda seguro: número real, fórmula DECLARADA y reconocida, o texto (las «fórmulas» de texto se neutralizan)."""
    if isinstance(v, dict) and "formula" in v:
        f = str(v["formula"]).strip()
        m = _FORMULA_OK.match(f)
        # 1.2: dentro del archivo los nombres van siempre en inglés; «=SUMA(B2:B3)» se abría como #¿NOMBRE? en cualquier Excel
        return f"={_FN_EN.get(m.group(1).upper(), m.group(1).upper())}{f[m.end(1):]}" if m else "'" + f
    if isinstance(v, bool) or v is None or isinstance(v, (int, float)):
        return v
    s = str(v)
    num = s.strip()
    # número real (no «007» ni teléfonos con ceros a la izquierda, que son texto)
    if re.fullmatch(r"-?(0|[1-9]\d*)([.,]\d+)?", num):
        return float(num.replace(",", ".")) if re.search(r"[.,]", num) else int(num)
    return "'" + s if _FORMULA_PELIGROSA.match(s) else s


def render_xlsx(spec: dict, path: Path) -> None:
    from openpyxl import Workbook
    from openpyxl.chart import BarChart, LineChart, Reference
    from openpyxl.styles import Font
    wb = Workbook()
    wb.remove(wb.active)
    for sh in spec["sheets"]:
        ws = wb.create_sheet(sh["name"][:31])
        if sh.get("header"):
            ws.append([str(h) for h in sh["header"]])
            for c in ws[1]:
                c.font = Font(bold=True)
        for row in sh["rows"]:
            ws.append([_celda(v) for v in row])
        for col in ws.columns:                                 # anchos acotados
            ancho = max((len(str(c.value)) for c in col if c.value is not None), default=8)
            ws.column_dimensions[col[0].column_letter].width = max(8, min(ancho + 2, 60))
        for ref, fmt in (sh.get("formats") or {}).items():
            if re.fullmatch(r"[A-Z]{1,3}", ref):
                for c in ws[ref][1 if sh.get("header") else 0:]:
                    c.number_format = str(fmt)[:40]
        if sh.get("freeze_header", True) and sh.get("header"):
            ws.freeze_panes = "A2"
        ch = sh.get("chart")
        if ch and ws.max_row > 1:
            g = BarChart() if ch.get("kind", "bar") == "bar" else LineChart()
            g.title = ch.get("title", "")
            for y in ch.get("y_cols") or [2]:
                g.add_data(Reference(ws, min_col=y, min_row=1, max_row=ws.max_row), titles_from_data=bool(sh.get("header")))
            g.set_categories(Reference(ws, min_col=ch.get("x_col", 1), min_row=2, max_row=ws.max_row))
            ws.add_chart(g, f"{chr(65 + min(ws.max_column + 1, 25))}2")
    wb.save(str(path))


# ── PDF: fuente por tramo ──
# Un solo carácter chino/japonés/coreano hacía que TODO el PDF usara la fuente CID (el español salía «T í tulo», espaciado). Ahora cada tramo
# lleva la suya; lo que ninguna fuente incluida puede dibujar (emojis) se informa con `sin_glifo`, porque el PDF lo deja en blanco.
_CJK_RUN = re.compile(r"[\u2e80-\u9fff\uac00-\ud7af\uf900-\ufaff\uff00-\uffef]+")
_BASE14 = ("Helvetica", "Times", "Courier")


def pdf_fonts(text: str) -> tuple[str, str]:
    """(normal, negrita) para el texto latino; registra también la fuente CID si el texto la necesita (la usa `pdf_runs`)."""
    from app.docspec.builder import _pdf_font_names
    if _CJK_RUN.search(text or ""):
        _pdf_font_names("中")
    return _pdf_font_names(_CJK_RUN.sub(" ", text or ""))


def _del_sistema() -> tuple[str, ...]:
    """Tipografías del equipo con más símbolos y alfabetos (✓ ★ ☐ cirílico, hebreo…). Solo si existen y se pueden leer: nunca son obligatorias."""
    global _SISTEMA
    if _SISTEMA is None:
        import os
        import sys

        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFError, TTFont
        if sys.platform == "darwin":
            rutas = ["/System/Library/Fonts/Supplemental/Arial Unicode.ttf", "/Library/Fonts/Arial Unicode.ttf", "/System/Library/Fonts/Apple Symbols.ttf"]
        elif os.name == "nt":
            base = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
            rutas = [str(base / "seguisym.ttf"), str(base / "arial.ttf")]
        else:
            rutas = ["/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/TTF/DejaVuSans.ttf", "/usr/share/fonts/dejavu-sans-fonts/DejaVuSans.ttf"]
        nombres = []
        for ruta in rutas:
            if not Path(ruta).is_file():
                continue
            nombre = f"AndromedaSistema{len(nombres)}"
            try:
                pdfmetrics.registerFont(TTFont(nombre, ruta))
                pdfmetrics.registerFontFamily(nombre, normal=nombre, bold=nombre, italic=nombre, boldItalic=nombre)
            except (TTFError, OSError, ValueError, KeyError):
                continue
            nombres.append(nombre)
        _SISTEMA = tuple(nombres)
    return _SISTEMA


_SISTEMA: tuple[str, ...] | None = None
_INVISIBLES = "\u200b\u200c\u200d\u2060\ufe0e\ufe0f\ufeff"


def _latinas(negrita: bool) -> tuple[str, ...]:
    """Fuentes de reserva, registradas: las dos incluidas (Vera y Work Sans: flechas, subíndices…) y las del equipo."""
    from app.docspec.builder import _pdf_font_names
    _pdf_font_names("₂")
    return (("Vera-Bold", "WorkSans-Bold") if negrita else ("Vera", "WorkSans-Regular")) + _del_sistema()


def _tiene_glifo(ch: str, font: str) -> bool:
    if ch.isspace():
        return True
    if font.startswith(_BASE14):
        return ch.encode("cp1252", "ignore") != b""
    if ord(ch) > 0xFFFF:               # reportlab escribe mal el mapa Unicode fuera del plano básico (un visor lo daría por dañado)
        return False
    from reportlab.pdfbase import pdfmetrics
    if font not in pdfmetrics.getRegisteredFontNames():
        _latinas(False)
    mapa = getattr(pdfmetrics.getFont(font).face, "charToGlyph", None)
    return mapa is None or bool(mapa.get(ord(ch)))


def pdf_runs(text: str, font: str) -> list[tuple[str, str]]:
    """Trocea `text` en [(fuente, tramo)]: CJK → fuente CID; lo que `font` no pueda dibujar → la primera de reserva que sí. Lo que ninguna
    puede dibujar (emojis en color) se omite del dibujo; quien exporta lo avisa con `aviso_glifos`."""
    out: list[tuple[str, str]] = []
    pos = 0

    def latino(seg: str) -> None:
        if not seg:
            return
        if all(_tiene_glifo(c, font) for c in seg):
            out.append((font, seg))
            return
        reserva = _latinas("Bold" in font)
        for c in seg:
            f = next((x for x in (font, *reserva) if _tiene_glifo(c, x)), None)
            if f is None:
                continue
            if out and out[-1][0] == f:
                out[-1] = (f, out[-1][1] + c)
            else:
                out.append((f, c))
    for m in _CJK_RUN.finditer(text or ""):
        latino(text[pos:m.start()])
        pdf_fonts(m.group(0))
        out.append(("STSong-Light", m.group(0)))
        pos = m.end()
    latino((text or "")[pos:])
    return out


def solo_dibujable(text: str) -> str:
    """`text` tal como puede salir en un PDF (sin emojis en color ni caracteres invisibles)."""
    return "".join(seg for _, seg in pdf_runs(str(text), "Vera"))


def pdf_fuente_unica(text: str, font: str) -> str:
    """Una sola fuente que dibuje todo `text` (los rótulos de los gráficos no admiten tramos)."""
    if _CJK_RUN.search(text):
        pdf_fonts(text)
        return "STSong-Light"
    return next((f for f in (font, *_latinas("Bold" in font)) if all(_tiene_glifo(c, f) for c in text)), font)


def pdf_width(text: str, font: str, size: float) -> float:
    from reportlab.pdfbase.pdfmetrics import stringWidth
    return sum(stringWidth(seg, f, size) for f, seg in pdf_runs(text, font))


def pdf_draw(canvas, x: float, y: float, text: str, font: str, size: float) -> None:
    from reportlab.pdfbase.pdfmetrics import stringWidth
    for f, seg in pdf_runs(text, font):
        canvas.setFont(f, size)
        canvas.drawString(x, y, seg)
        x += stringWidth(seg, f, size)


def aviso_glifos(texts) -> list[str]:
    """Aviso (o lista vacía) con los caracteres que el PDF no puede dibujar y por eso omite."""
    faltan: list[str] = []
    for t in map(str, texts):
        ok = set(solo_dibujable(t))
        faltan += [c for c in t if c not in ok and c not in faltan and c not in _INVISIBLES and not c.isspace() and ord(c) >= 32]
    return [f"caracteres que el PDF no puede dibujar y se omiten: {' '.join(faltan[:12])}"] if faltan else []


def _lineas_codigo(text: str, size: float, width: float) -> list[str]:
    """Parte las líneas de código más anchas que la página (antes se cortaban en el margen derecho)."""
    out = []
    for ln in str(text or "").replace("\t", "    ").split("\n"):
        while len(ln) > 1 and pdf_width(ln, "Courier", size) > width:
            k = min(len(ln), int(width / (size * 0.6)))
            while k > 1 and pdf_width(ln[:k], "Courier", size) > width:
                k -= 1
            out.append(ln[:k])
            ln = ln[k:]
        out.append(ln)
    return out


def render_pdf(spec: dict, path: Path, *, base_dir: Path | None = None, draw_block=None) -> None:
    """`draw_block(bloque, estilo, ancho) -> [flowables]`: igual que en `render_docx`."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import cm
    from reportlab.platypus import Image as RLImage, ListFlowable, ListItem, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle, XPreformatted

    todo = spec.get("title", "") + " ".join(str(b.get("text", "")) + " ".join(map(str, b.get("items", []))) +
                                              " ".join(str(c) for f in [b.get("header") or [], *(b.get("rows") or [])] for c in f) for b in spec["blocks"])
    normal, negrita = pdf_fonts(todo)
    # Use portable PDF families only if every character fits WinAnsi.
    if todo.encode("cp1252", "ignore").decode("cp1252") == todo:
        aliases = {"Georgia": "Times", "Palatino": "Times", "Helvetica": "Helvetica", "Verdana": "Helvetica", "Menlo": "Courier"}
        body = aliases.get(spec.get("font_body"))
        heading = aliases.get(spec.get("font_headings"))
        if body:
            normal = "Times-Roman" if body == "Times" else body
        if heading:
            negrita = heading + "-Bold"
    st = getSampleStyleSheet()
    cuerpo = ParagraphStyle("c", parent=st["BodyText"], fontName=normal, fontSize=10.5, leading=14)
    cuerpo_cjk = ParagraphStyle("cj", parent=cuerpo, wordWrap="CJK")
    th = spec.get("theme") or {}                              # ART2-016
    if th.get("text"):
        cuerpo.textColor = cuerpo_cjk.textColor = colors.HexColor(th["text"])
    tit = {n: ParagraphStyle(f"h{n}", parent=st[f"Heading{n}"], fontName=negrita, **({"textColor": colors.HexColor(th["primary"])} if th.get("primary") else {})) for n in (1, 2, 3)}

    def esc(t):
        from xml.sax.saxutils import escape
        t = "" if t is None else str(t)
        out = []
        for parte in _EN_LINEA.split(t):
            m = _ENLACE.fullmatch(parte)
            if m:
                out.append(f'<a href="{escape(m.group(2), {chr(34): "&quot;"})}" color="#1c5fc7"><u>{tramos(m.group(1))}</u></a>')
            elif parte.startswith("**") and parte.endswith("**") and len(parte) > 4:
                out.append(f"<b>{tramos(parte[2:-2])}</b>")
            elif parte.startswith("*") and parte.endswith("*") and len(parte) > 2 and not parte.startswith("**"):
                out.append(f"<i>{tramos(parte[1:-1])}</i>")
            elif parte.startswith("`") and parte.endswith("`") and len(parte) > 2:
                out.append(tramos(parte[1:-1], "Courier"))
            else:
                out.append(tramos(parte))
        return "".join(out)

    def tramos(t, font=None):
        from xml.sax.saxutils import escape
        return "".join(escape(seg) if f == normal else f'<font name="{f}">{escape(seg)}</font>' for f, seg in pdf_runs(t, font or normal))

    def parrafo(t, estilo=None):
        """Párrafo del cuerpo. El ajuste «CJK» (parte en cualquier carácter) solo si el texto es sobre todo CJK: en español cortaría palabras."""
        n = sum(len(m) for m in _CJK_RUN.findall(str(t or "")))
        return Paragraph(esc(t), estilo or (cuerpo_cjk if n and n * 3 >= len(str(t)) else cuerpo))
    flow = [Paragraph(esc(spec.get("title", "")), ParagraphStyle("t", parent=st["Title"], fontName=negrita, **({"textColor": colors.HexColor(th["primary"])} if th.get("primary") else {}))), Spacer(1, 6)] \
        if spec.get("show_title", True) else []
    for b in printable_blocks(spec, draw_block.blocks if draw_block else ()):
        t = b["type"]
        if draw_block and t in draw_block.blocks:
            flow += draw_block(b, parrafo, A4[0] - 4 * cm)
        elif t == "heading":
            flow.append(Paragraph(esc(b.get("text")), tit[b.get("level", 1)]))
        elif t == "paragraph":
            flow.append(parrafo(b.get("text")))
        elif t == "code":
            lineas = _lineas_codigo(b.get("text", ""), 8.5, A4[0] - 4 * cm - 12)
            flow.append(XPreformatted("\n".join(tramos(ln, "Courier") for ln in lineas) or " ", ParagraphStyle("code", fontName="Courier", fontSize=8.5, leading=10)))
        elif t == "list":
            items = [ListItem(parrafo(it if isinstance(it, str) else item_text(it)),
                              leftIndent=12 + 12 * (0 if isinstance(it, str) else int(it.get("level", 0)))) for it in b.get("items", [])]
            flow.append(ListFlowable(items, bulletType="1" if b.get("ordered") else "bullet", bulletFontName=normal))
        elif t == "table":
            datos = ([[parrafo(h) for h in b["header"]]] if b.get("header") else []) + \
                    [[parrafo("" if v is None else v) for v in r] for r in b.get("rows", [])]
            if datos:
                ncol = max(len(r) for r in datos)
                datos = [r + [""] * (ncol - len(r)) for r in datos]
                tb = Table(datos, repeatRows=1 if b.get("header") else 0, colWidths=[(A4[0] - 4 * cm) / ncol] * ncol)
                tb.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.4, colors.grey), ("VALIGN", (0, 0), (-1, -1), "TOP")] +
                                       ([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e8ecf4"))] if b.get("header") else [])))
                flow.append(tb)
        elif t == "image":                                   # ART2-003: antes se descartaba en silencio
            f = _asset_inside(base_dir or path.parent, str(b.get("path", "")))
            if f is not None and f.is_file() and f.suffix.lower() in (".png", ".jpg", ".jpeg", ".gif", ".bmp"):
                from PIL import Image as _PI
                with _PI.open(f) as im:
                    iw, ih = im.size
                sc = min(1.0, (A4[0] - 4 * cm) / iw, (A4[1] - 6 * cm) / ih)
                flow.append(RLImage(str(f), width=iw * sc, height=ih * sc))
                if b.get("alt"):
                    flow.append(parrafo(b["alt"]))
        elif t == "page_break":
            flow.append(PageBreak())
        flow.append(Spacer(1, 4))

    def pie(canvas, doc):
        canvas.setFont(normal, 8)
        canvas.drawRightString(A4[0] - 2 * cm, 1.2 * cm, str(doc.page))
    pie_f = pie if spec.get("page_numbers", True) else (lambda c, d: None)
    SimpleDocTemplate(str(path), pagesize=A4, title=spec.get("title", ""), leftMargin=2 * cm, rightMargin=2 * cm).build(
        flow, onFirstPage=pie_f, onLaterPages=pie_f)


# ── ART2-014: patrón maestro por tema (fuente única; el visor de Slides lo replica en slidemodel.js) ──────────────────────────────
# bar: top | left | bottom | none · footer: título de la presentación y nº de diapositiva (no en portada ni sección).
MASTERS = {
    "plain": {"bar": "none", "footer": False},
    "claro": {"bar": "top", "footer": True},
    "oscuro": {"bar": "left", "footer": True},
    "sobrio": {"bar": "bottom", "footer": True},
}


def resolve_master(theme: dict | None) -> dict:
    """Patrón del tema. Sin `master` (presentaciones anteriores) = «plain»: nada cambia respecto a lo que ya exportaban."""
    return MASTERS.get(str((theme or {}).get("master") or "plain"), MASTERS["plain"])


def master_footer(spec: dict, s: dict, n: int, total: int) -> str:
    """Texto de pie del patrón maestro (vacío si el patrón no lo lleva o la diapositiva es portada/sección)."""
    m = resolve_master(spec.get("theme"))
    if not m["footer"] or s.get("layout") in ("title", "section"):
        return ""
    return f"{str(spec.get('title') or '')[:60]} · {n}/{total}"


def slide_image_bytes(s: dict, assets_dir: Path | None = None) -> bytes | None:
    """Bytes de la imagen de una diapositiva: data URI (`image`) o activo referenciado por hash (`image_ref`).
    Un activo cuyo hash no coincide NO se usa (ExportError en quien lo llama si necesita avisar). None si no hay imagen o no se puede leer."""
    import base64
    import hashlib
    ref = s.get("image_ref")
    if isinstance(ref, dict) and assets_dir is not None:
        name = str(ref.get("asset", ""))
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,80}", name) or name.startswith("."):
            return None
        f = Path(assets_dir) / name
        if not f.is_file():
            return None
        raw = f.read_bytes()
        return raw if hashlib.sha256(raw).hexdigest() == ref.get("sha256") else None
    img = s.get("image")
    if isinstance(img, str) and "," in img:
        try:
            return base64.b64decode(img.split(",", 1)[1])
        except Exception:                                                         # noqa: BLE001
            return None
    return None


def _rgb(h: str):
    from pptx.dml.color import RGBColor
    return RGBColor.from_string(h.lstrip("#").upper())


def _pptx_imagen(sl, raw: bytes, Inches) -> None:
    """Imagen (bytes) centrada en la zona de contenido de 11,7 × 5,6 in, sin deformarla."""
    import io as _io
    from PIL import Image
    with Image.open(_io.BytesIO(raw)) as im:
        iw, ih = im.size
        if im.format not in ("PNG", "JPEG", "GIF", "BMP", "TIFF"):        # WebP: se admite al subirla pero PowerPoint/python-pptx no la lee
            buf = _io.BytesIO()
            im.convert("RGBA").save(buf, "PNG")
            raw = buf.getvalue()
    bw, bh = 11.7, 5.6
    sc = min(bw / iw, bh / ih)
    w, h = iw * sc, ih * sc
    sl.shapes.add_picture(_io.BytesIO(raw), Inches(0.8 + (bw - w) / 2), Inches(1.5 + (bh - h) / 2), Inches(w), Inches(h))


def _lineas_estimadas(text: str, size: float, width_pt: float, bold: bool) -> int:
    """Líneas que ocupará un texto en una caja de PowerPoint (métrica de Helvetica ≈ Calibri/Arial; CJK y emojis, 1 em)."""
    from reportlab.pdfbase.pdfmetrics import stringWidth
    font = "Helvetica-Bold" if bold else "Helvetica"

    def ancho(t: str) -> float:
        lat = t.encode("cp1252", "ignore").decode("cp1252")
        return stringWidth(lat, font, size) + (len(t) - len(lat)) * size
    n = 0
    for para in str(text).split("\n"):
        cur, n = 0.0, n + 1
        esp = ancho(" ")
        for w in para.split(" "):
            a = ancho(w)
            if cur and cur + esp + a > width_pt:
                n, cur = n + 1, 0.0
            if a > width_pt:
                n += int(a // width_pt)
                a = a % width_pt
            cur += a + (esp if cur else 0)
    return n


def _pt_que_cabe(lineas: list[str], w_in: float, h_in: float, size: int, bold: bool = False, minimo: int = 9) -> int:
    """Mayor tamaño ≤ `size` con el que el texto cabe en la caja (márgenes de PowerPoint incluidos). Antes el texto largo pisaba lo de debajo."""
    w, h = (w_in - 0.2) * 72, (h_in - 0.1) * 72
    while size > minimo and sum(_lineas_estimadas(t, size, w, bold) for t in lineas) * size * 1.2 > h:
        size -= 1
    return size


def render_pptx(spec: dict, path: Path, *, assets_dir: Path | None = None) -> None:
    from pptx import Presentation
    from pptx.chart.data import CategoryChartData
    from pptx.enum.chart import XL_CHART_TYPE, XL_TICK_LABEL_POSITION
    from pptx.util import Inches, Pt
    th = {"primary": "#3B5BDB", "background": "#FFFFFF", "text": "#1F2937", **(spec.get("theme") or {})}
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)

    def fondo(sl):
        sl.background.fill.solid()
        sl.background.fill.fore_color.rgb = _rgb(th["background"])

    def caja(sl, x, y, w, h, lineas, size=20, bold=False, color=None):
        tb = sl.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
        tf = tb.text_frame
        tf.word_wrap = True
        size = _pt_que_cabe(lineas, w, h, size, bold)
        for i, ln in enumerate(lineas):
            p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
            p.text = ln
            p.font.size, p.font.bold = Pt(size), bold
            p.font.color.rgb = _rgb(color or th["text"])
        return tb
    master = resolve_master(spec.get("theme"))
    total = len(spec["slides"])

    def decor(sl, s, n):
        """Patrón maestro: barra de acento y pie (ART2-014). Mismo patrón que el visor."""
        from pptx.enum.shapes import MSO_SHAPE
        bar = master["bar"]
        if bar != "none":
            x, y, w, h = {"top": (0, 0, 13.333, 0.14), "left": (0, 0, 0.18, 7.5), "bottom": (0, 7.36, 13.333, 0.14)}[bar]
            r = sl.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(x), Inches(y), Inches(w), Inches(h))
            r.fill.solid()
            r.fill.fore_color.rgb = _rgb(th["primary"])
            r.line.fill.background()
        pie = master_footer(spec, s, n, total)
        if pie:
            caja(sl, 0.6, 6.95, 12.1, 0.4, [pie], 11)
    for n, s in enumerate(spec["slides"], 1):
        sl = prs.slides.add_slide(prs.slide_layouts[6])
        fondo(sl)
        decor(sl, s, n)
        lay = s["layout"]
        if lay in ("title", "section"):
            caja(sl, 0.8, 2.6, 11.7, 1.4, [s["title"]], 40, True, th["primary"])
            if s.get("subtitle"):
                caja(sl, 0.8, 4.0, 11.7, 1.6, [s["subtitle"]], 22)
        else:
            caja(sl, 0.6, 0.4, 12.1, 1.0, [s["title"]], 30, True, th["primary"])
            if lay == "bullets":
                caja(sl, 0.8, 1.6, 11.7, 5.4, ["• " + b for b in s.get("bullets", [])], 20)
            elif lay == "two_columns":
                caja(sl, 0.8, 1.6, 5.7, 5.4, ["• " + b for b in s.get("left", [])], 18)
                caja(sl, 6.9, 1.6, 5.7, 5.4, ["• " + b for b in s.get("right", [])], 18)
            elif lay == "quote":
                caja(sl, 1.2, 2.2, 10.9, 3.0, [f"«{s.get('quote', '')}»"], 28)
            elif lay == "image" and (s.get("image") or s.get("image_ref")):
                raw = slide_image_bytes(s, assets_dir)
                if raw is None:
                    raise ValueError(f"la imagen de la diapositiva {n} no se pudo leer (activo ausente o con hash distinto)")
                _pptx_imagen(sl, raw, Inches)
            elif lay == "table" and s.get("table"):
                tb = s["table"]
                filas = ([tb["header"]] if tb.get("header") else []) + list(tb.get("rows") or [])
                ncol = max([len(r) for r in filas] or [1])
                if filas:
                    fh = min(0.5, 5.2 / len(filas))                       # 13 filas caben en la zona de contenido
                    pt = 14 if len(filas) <= 8 else 11
                    ancho = 11.7 / ncol

                    def alto(sz):
                        m = 0.1 if sz >= 11 else 0.04                     # márgenes de celda: menores con letra pequeña
                        return sum(max(_lineas_estimadas(str(v if v is not None else ""), sz, (ancho - 2 * m) * 72, i == 0) for v in (r or [""])) * sz * 1.2 / 72 + m
                                   for i, r in enumerate(filas))
                    while pt > 7 and alto(pt) > 5.3:
                        pt -= 1
                    tab = sl.shapes.add_table(len(filas), ncol, Inches(0.8), Inches(1.6), Inches(11.7), Inches(fh * len(filas))).table
                    tsz = Pt(pt)
                    for i, r in enumerate(filas):
                        for j in range(ncol):
                            tab.cell(i, j).text = str(r[j]) if j < len(r) and r[j] is not None else ""
                            if pt < 11:
                                ce = tab.cell(i, j)
                                ce.margin_left = ce.margin_right = Inches(0.04)
                                ce.margin_top = ce.margin_bottom = Inches(0.02)
                            for par in tab.cell(i, j).text_frame.paragraphs:
                                par.font.size = tsz
            elif lay == "chart" and s.get("chart"):
                c = s["chart"]
                cd = CategoryChartData()
                cd.categories = c.get("categories", [])
                for se in c.get("series", []):
                    cd.add_series(se["name"], se["values"])
                tipo = {"bar": XL_CHART_TYPE.COLUMN_CLUSTERED, "line": XL_CHART_TYPE.LINE, "pie": XL_CHART_TYPE.PIE}.get(c.get("kind"), XL_CHART_TYPE.COLUMN_CLUSTERED)
                ch = sl.shapes.add_chart(tipo, Inches(0.8), Inches(1.6), Inches(11.7), Inches(5.4), cd).chart
                if tipo != XL_CHART_TYPE.PIE:            # con valores negativos las categorías quedaban encima de las barras
                    ch.category_axis.tick_label_position = XL_TICK_LABEL_POSITION.LOW
        if s.get("notes"):
            sl.notes_slide.notes_text_frame.text = s["notes"]
    prs.core_properties.title = spec.get("title", "")
    prs.save(str(path))


RENDERERS = {".docx": render_docx, ".xlsx": render_xlsx, ".pdf": render_pdf, ".pptx": render_pptx}
