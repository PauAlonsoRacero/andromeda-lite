"""docs_engine.py — documentos con el acabado del estilo: Word (gráficos nativos, notas, tablas) y PDF editorial.

El PDF de un documento con tema sale de Typst (portada, índice con páginas, notas al pie, cabeceras); sin el complemento, o si el documento es de
los de siempre, de reportlab con los mismos bloques. `engine_for` dice cuál se va a usar, y la exportación lo cuenta."""
from __future__ import annotations

import base64
import io
import re
from pathlib import Path

from app.docspec.pipeline import render as R
from app.environments import office_chart, scene, typst_engine
from app.environments.color import contrast, mix, readable_on
from app.environments.design_system import Style, office_font, resolve, to_typst
from app.environments.layers import paint_pdf, render_png, svg_from_board
from app.environments.typst_engine import lit

TONES = {"info": "accent", "positive": "positive", "warning": "warning", "negative": "negative"}
INDEX = {"es": "Índice", "ca": "Índex", "en": "Contents", "de": "Inhalt", "fr": "Sommaire", "zh": "目录"}
_NB = "\u00a0"


def _lang(spec: dict) -> str:
    return str(spec.get("lang") or "es")[:2]


def chart_alt(b: dict) -> str:
    c = b.get("chart") or {}
    return f"{b.get('text') or ''}: " + "; ".join(f"{s['name']} " + ", ".join(f"{k} {v:g}" for k, v in zip(c.get("categories") or [], s["values"], strict=False)) for s in c.get("series") or [])


def _liso(text) -> str:
    """El texto sin sus marcas de formato."""
    return R._ENLACE.sub(r"\1", str(text or "")).replace("**", "").replace("*", "").replace("`", "")      # noqa: SLF001


A4 = (794, 1123)                                           # A4 en píxeles de 96 por pulgada


def cover_board(spec: dict, st: Style, *, text: bool = True) -> dict:
    """Portada como lienzo A4: la misma composición que abre una presentación. Sin `text`, solo el fondo (las letras las pone Word o Typst, seleccionables)."""
    intro = " ".join(_liso(b.get("text", "")) for b in _intro(spec)) if text else ""
    b = scene.compose({"layout_id": "hero", "title": spec.get("title", "") or "·", "subtitle": intro[:300]}, st, *A4, lang=_lang(spec), logo=text).board
    return b if text else {**b, "layers": [ly for ly in b["layers"] if ly["name"] == "motivo"]}


def tone_colors(st: Style, tone: str) -> tuple[str, str, str]:
    """(filete, fondo, texto) de una nota: el fondo es el color del tono muy diluido y el texto se sigue leyendo encima."""
    borde = st.colors[TONES.get(tone, "accent")]
    fondo = mix(st.colors["background"], borde, 0.08)
    texto = st.colors["text"]
    return borde, fondo, texto if contrast(texto, fondo) >= 4.5 else readable_on(fondo)


# ── Word ──
class _Extra:
    """Bloques que `docspec` no sabe dibujar: los pone este módulo."""
    blocks = ("callout", "chart")

    def __init__(self, st: Style):
        self.st = st

    def __call__(self, doc, b: dict) -> None:
        from docx.shared import RGBColor
        if b["type"] == "chart":
            if b.get("text"):
                p = doc.add_paragraph()
                p.add_run(b["text"]).bold = True
                p.paragraph_format.keep_with_next = True
            sec = doc.sections[-1]
            ancho = sec.page_width - sec.left_margin - sec.right_margin
            office_chart.add_to_docx(doc, b["chart"], self.st, width=ancho, height=int(ancho * 0.5), alt=chart_alt(b))
            return
        borde, fondo, texto = tone_colors(self.st, b.get("tone", "info"))
        p = doc.add_paragraph()
        R._inline_runs(p, b.get("text", ""))                                    # noqa: SLF001 — el mismo formato en línea que los párrafos
        for r in p.runs:
            r.font.color.rgb = RGBColor.from_string(texto[1:].upper())
        _box(p, borde, fondo)


def _box(p, borde: str, fondo: str) -> None:
    from docx.oxml import parse_xml
    from docx.oxml.ns import nsdecls
    from docx.shared import Pt
    ppr = p._p.get_or_add_pPr()                                                 # noqa: SLF001
    aire = "".join(f'<w:{k} w:val="single" w:sz="4" w:space="7" w:color="{fondo[1:].upper()}"/>' for k in ("bottom", "right"))      # Word no tiene relleno de párrafo: lo da un borde del color del fondo
    ppr.insert_element_before(parse_xml(f'<w:pBdr {nsdecls("w")}><w:top w:val="single" w:sz="4" w:space="7" w:color="{fondo[1:].upper()}"/><w:left w:val="single" w:sz="24" w:space="8" w:color="{borde[1:].upper()}"/>{aire}</w:pBdr>'),
                              "w:shd", "w:tabs", "w:suppressAutoHyphens", "w:spacing", "w:ind", "w:jc", "w:rPr")
    ppr.insert_element_before(parse_xml(f'<w:shd {nsdecls("w")} w:val="clear" w:color="auto" w:fill="{fondo[1:].upper()}"/>'), "w:tabs", "w:suppressAutoHyphens", "w:spacing", "w:ind", "w:jc", "w:rPr")
    p.paragraph_format.left_indent = Pt(12)
    p.paragraph_format.right_indent = Pt(8)
    p.paragraph_format.space_before = p.paragraph_format.space_after = Pt(14)


def _finish_docx(spec: dict, st: Style):
    """Acabado del tema en los ESTILOS del documento (no en cada párrafo): cambiarlos en Word cambia todo."""
    def go(doc) -> None:
        from docx.oxml import OxmlElement, parse_xml
        from docx.oxml.ns import nsdecls, qn
        from docx.shared import Pt, RGBColor
        rgb = lambda k: RGBColor.from_string(st.colors[k][1:].upper())          # noqa: E731
        for names, role in ((("Normal",), "body"), (("Title", "Heading 1", "Heading 2", "Heading 3"), "heading")):
            for n in names:
                e = doc.styles[n]
                e.font.name = office_font(st, role)
                rf = e.element.get_or_add_rPr().get_or_add_rFonts()
                for a in ("asciiTheme", "hAnsiTheme", "eastAsiaTheme", "cstheme"):
                    rf.attrib.pop(qn("w:" + a), None)
        for n, size, color, antes in (("Title", 28, "text", 0), ("Heading 1", 18, "primary", 18), ("Heading 2", 14, "text", 14), ("Heading 3", 12, "text", 10)):
            e = doc.styles[n]
            e.font.size, e.font.bold, e.font.color.rgb = Pt(size), True, rgb(color)
            e.paragraph_format.space_before, e.paragraph_format.space_after = Pt(antes), Pt(6)
            b = e.element.find(f"{qn('w:pPr')}/{qn('w:pBdr')}")
            if b is not None:                                                    # el filete azul de «Title» de la plantilla de python-docx
                b.getparent().remove(b)
        body = doc.styles["Normal"]
        body.font.size, body.font.color.rgb = Pt(10.5), rgb("text")
        body.paragraph_format.space_after, body.paragraph_format.line_spacing = Pt(7), 1.3
        for p in doc.paragraphs:
            if p.style.name in ("Title", "Heading 1", "Heading 2", "Heading 3"):
                for r in p.runs:
                    r.font.color.rgb = rgb("primary" if p.style.name == "Heading 1" else "text")
        lado = st.colors["border"][1:].upper()
        for t in doc.tables:
            pr = t._tbl.tblPr                                                    # noqa: SLF001
            pr.append(parse_xml(f'<w:tblBorders {nsdecls("w")}>' + "".join(f'<w:{k} w:val="{"nil" if k in ("left", "right", "insideV") else "single"}" w:sz="4" w:space="0" w:color="{lado}"/>'
                                                                                       for k in ("top", "left", "bottom", "right", "insideH", "insideV")) + "</w:tblBorders>"))
            fila = t.rows[0]
            if any(r.bold for c in fila.cells for p in c.paragraphs for r in p.runs):
                fila._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))    # noqa: SLF001 — la cabecera se repite en cada página
                for c in fila.cells:
                    c._tc.get_or_add_tcPr().append(parse_xml(f'<w:shd {nsdecls("w")} w:val="clear" w:color="auto" w:fill="{st.colors["primary"][1:].upper()}"/>'))   # noqa: SLF001
                    for p in c.paragraphs:
                        for r in p.runs:
                            r.font.color.rgb = rgb("on-primary")
            cabecera = fila._tr.trPr is not None and len(fila._tr.trPr)          # noqa: SLF001
            for i, row in enumerate(t.rows):
                for j, c in enumerate(row.cells):
                    if i and i % 2 == 0:                                         # filas alternas: se siguen mejor con la vista
                        c._tc.get_or_add_tcPr().append(parse_xml(f'<w:shd {nsdecls("w")} w:val="clear" w:color="auto" w:fill="{st.colors["surface"][1:].upper()}"/>'))   # noqa: SLF001
                    for p in c.paragraphs:
                        p.paragraph_format.space_after = Pt(4)
                        p.paragraph_format.space_before = Pt(4)
                        if j and (_numerica(t, j) if i == 0 and cabecera else scene._bp.number(c.text) is not None):           # noqa: SLF001
                            p.alignment = 2
        if st.dark:                                                              # el fondo de página de Word no se imprime: en oscuro se declara y se muestra
            doc.element.insert(0, parse_xml(f'<w:background {nsdecls("w")} w:color="{st.colors["background"][1:].upper()}"/>'))
            doc.settings.element.append(OxmlElement("w:displayBackgroundShape"))
        toc = next((b for b in spec["blocks"] if b["type"] == "toc"), None)
        if toc is not None:
            _toc_field(doc, spec)
        if spec.get("cover") and doc.paragraphs and doc.paragraphs[0].style.name == "Title":
            _cover(doc, spec, st)
        if spec.get("page_numbers", True) and spec.get("title"):                 # encabezado corrido con el nombre del documento
            p = doc.sections[0].header.paragraphs[0]
            r = p.add_run(spec["title"][:90])
            r.font.size, r.font.color.rgb = Pt(8.5), rgb("muted")
    return go


def _numerica(t, j: int) -> bool:
    """¿La columna `j` lleva solo cifras? Entonces su rótulo se alinea con ellas."""
    v = [r.cells[j].text for r in t.rows[1:]]
    return any(v) and all(not x or scene._bp.number(x) is not None for x in v)    # noqa: SLF001


def _toc_field(doc, spec: dict) -> None:
    """La lista impresa del índice se envuelve en un campo TOC: Word lo actualiza con los números de página."""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    heads = [b.get("text", "") for b in spec["blocks"] if b["type"] == "heading"]
    ps = doc.paragraphs
    for i in range(len(ps) - len(heads) + 1):
        if heads and [p.text for p in ps[i:i + len(heads)]] == [_liso(h) for h in heads] and ps[i].style.name.startswith("List"):   # noqa: SLF001
            def fld(kind: str, instr: str | None = None):
                r = OxmlElement("w:r")
                e = OxmlElement("w:instrText" if instr else "w:fldChar")
                if instr:
                    e.text = instr
                    e.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
                else:
                    e.set(qn("w:fldCharType"), kind)
                r.append(e)
                return r
            nivel = [int(b.get("level", 1)) for b in spec["blocks"] if b["type"] == "heading"]
            for p, n in zip(ps[i:i + len(heads)], nivel, strict=True):           # entradas de índice, no una lista numerada
                p.style = doc.styles["Normal"]
                if p._p.pPr.numPr is not None:                                   # noqa: SLF001
                    p._p.pPr.remove(p._p.pPr.numPr)                              # noqa: SLF001
                p.paragraph_format.left_indent = 160000 * (n - 1)
            for r in reversed((fld("begin"), fld("", ' TOC \\o "1-3" \\h \\z \\u '), fld("separate"))):
                ppr = ps[i]._p.pPr                                               # noqa: SLF001
                ppr.addnext(r)
            ps[i + len(heads) - 1]._p.append(fld("end"))                         # noqa: SLF001
            return


def _cover(doc, spec: dict, st: Style) -> None:
    """Portada: fondo a sangre con el dibujo del tema, título y entradilla encima, y salto de página. Si hay de qué, un índice en la página siguiente."""
    from docx.enum.text import WD_BREAK
    from docx.shared import Pt, RGBColor
    d = scene.deep(st)
    ps = doc.paragraphs
    ps[0].paragraph_format.space_before = Pt(96)
    ps[0].paragraph_format.line_spacing = 1.05
    ps[0].paragraph_format.space_after = Pt(16)
    for r in ps[0].runs:
        r.font.size, r.font.color.rgb = Pt(38), RGBColor.from_string(d["ink"][1:].upper())
    n = len(_intro(spec))
    for p in ps[1:1 + n]:
        for r in p.runs:
            r.font.size, r.font.color.rgb = Pt(15), RGBColor.from_string(d["soft"][1:].upper())
    _behind(doc, ps[0], render_png(cover_board(spec, st, text=False), 1.5))
    ps[n].add_run().add_break(WD_BREAK.PAGE)
    doc.sections[0].different_first_page_header_footer = True
    doc.sections[0].first_page_header.is_linked_to_previous = doc.sections[0].first_page_footer.is_linked_to_previous = False      # vacíos de verdad
    heads = [b for b in spec["blocks"] if b["type"] == "heading" and int(b.get("level", 1)) <= 2]
    if len(heads) >= 3 and not any(b["type"] == "toc" for b in spec["blocks"]):
        _toc_page(doc, ps[n], heads, INDEX.get(_lang(spec), INDEX["en"]), st)


def _behind(doc, p, png: bytes) -> None:
    """Imagen del tamaño de la página, detrás del texto y anclada a la esquina de la hoja."""
    from docx.oxml import parse_xml
    from docx.oxml.ns import nsdecls, qn
    sec = doc.sections[0]
    run = p.add_run()
    en_linea = run.add_picture(io.BytesIO(png), width=sec.page_width, height=sec.page_height)._inline       # noqa: SLF001
    ancla = parse_xml(f'<wp:anchor {nsdecls("wp", "a", "pic", "r")} distT="0" distB="0" distL="0" distR="0" simplePos="0" relativeHeight="0" behindDoc="1" locked="1" layoutInCell="1" allowOverlap="1">'
                      '<wp:simplePos x="0" y="0"/><wp:positionH relativeFrom="page"><wp:posOffset>0</wp:posOffset></wp:positionH><wp:positionV relativeFrom="page"><wp:posOffset>0</wp:posOffset></wp:positionV>'
                      f'<wp:extent cx="{sec.page_width}" cy="{sec.page_height}"/><wp:wrapNone/></wp:anchor>')
    for hijo in list(en_linea):
        if hijo.tag != qn("wp:extent") and hijo.tag != qn("wp:effectExtent"):
            ancla.append(hijo)
    en_linea.getparent().replace(en_linea, ancla)
    pr = ancla.find(qn("wp:docPr"))
    pr.set("name", "Portada")
    pr.set("descr", "")


def _toc_page(doc, tras, heads: list[dict], rotulo: str, st: Style) -> None:
    """Página de índice. Las entradas van dentro de un campo TOC: Word pone los números de página al actualizarlo (F9)."""
    from docx.enum.text import WD_BREAK
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Pt, RGBColor

    def nuevo(texto: str = ""):
        p = doc.add_paragraph()
        if texto:
            p.add_run(texto)
        ant[0].addnext(p._p)                                                     # noqa: SLF001
        ant[0] = p._p                                                            # noqa: SLF001
        return p
    ant = [tras._p]                                                              # noqa: SLF001
    t = nuevo(rotulo)                                                            # con aspecto de título pero sin serlo: el índice no se cita a sí mismo
    t.runs[0].font.size, t.runs[0].bold, t.runs[0].font.name = Pt(20), True, office_font(st, "heading")
    t.runs[0].font.color.rgb = RGBColor.from_string(st.colors["primary"][1:].upper())
    t.paragraph_format.space_after = Pt(14)
    filas = []
    for b in heads:
        p = nuevo(_liso(b.get("text", "")))
        n = int(b.get("level", 1))
        p.paragraph_format.left_indent, p.paragraph_format.space_after = Pt(16 * (n - 1)), Pt(6)
        p.runs[0].bold = n == 1
        filas.append(p)

    def campo(kind: str, instr: str = ""):
        r, e = OxmlElement("w:r"), OxmlElement("w:instrText" if instr else "w:fldChar")
        if instr:
            e.text = instr
            e.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
        else:
            e.set(qn("w:fldCharType"), kind)
        r.append(e)
        return r
    for r in reversed((campo("begin"), campo("", ' TOC \\o "1-2" \\h \\z \\u '), campo("separate"))):
        filas[0]._p.get_or_add_pPr().addnext(r)                                  # noqa: SLF001
    filas[-1]._p.append(campo("end"))                                            # noqa: SLF001
    filas[-1].add_run().add_break(WD_BREAK.PAGE)


def _intro(spec: dict) -> list[dict]:
    """Párrafos de antes del primer título: la entradilla de la portada."""
    out = []
    for b in spec["blocks"]:
        if b["type"] != "paragraph" or b.get("id") in {x.get("source") for x in spec["blocks"] if x["type"] == "footnote"}:
            break
        out.append(b)
    return out[:3] if len(out) < len(spec["blocks"]) else []


def render_docx(spec: dict, path: Path, st: Style | None, *, base_dir: Path | None = None) -> None:
    """Con estilo, documento acabado; sin él, el de siempre (pero con los gráficos nativos)."""
    R.render_docx({**spec, "theme": {}} if st else spec, path, base_dir=base_dir, draw_block=_Extra(st or resolve("swiss_minimal")), finish=_finish_docx(spec, st) if st else None)


# ── PDF ──
def engine_for(st: Style | None) -> str:
    return "typst" if st and typst_engine.available() else "reportlab"


class _Flow:
    blocks = ("callout", "chart")

    def __init__(self, st: Style, lang: str):
        self.st, self.lang = st, lang

    def __call__(self, b: dict, para, width: float) -> list:
        from reportlab.lib.colors import HexColor
        from reportlab.platypus import Flowable, KeepTogether, Table, TableStyle
        if b["type"] == "callout":
            borde, fondo, _ = tone_colors(self.st, b.get("tone", "info"))
            t = Table([[para(b.get("text", ""))]], colWidths=[width])
            t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), HexColor(fondo)), ("LINEBEFORE", (0, 0), (0, -1), 3, HexColor(borde)), ("LEFTPADDING", (0, 0), (-1, -1), 10)]))
            return [t]
        lienzo = scene.chart_board(b["chart"], self.st, lang=self.lang)
        k = width / lienzo["width"]

        class Fig(Flowable):
            def wrap(self, *_):
                return width, lienzo["height"] * k

            def draw(self):
                paint_pdf(self.canv, lienzo, k)
        return [KeepTogether([*([para(f"**{b['text']}**")] if b.get("text") else []), Fig()])]


def render_pdf(spec: dict, path: Path, st: Style | None, *, base_dir: Path | None = None) -> str:
    """Escribe el PDF y devuelve el motor usado."""
    if engine_for(st) == "typst":
        src, files = to_typst_source(spec, st, base_dir)
        path.write_bytes(typst_engine.compile(src, files))
        return "typst"
    R.render_pdf(spec, path, base_dir=base_dir, draw_block=_Flow(st or resolve("swiss_minimal"), _lang(spec)))
    return "reportlab"


def _inline(text) -> str:
    """Texto con **negrita**, *cursiva*, `código` y enlaces → contenido de Typst. Todo lo demás va en cadenas."""
    out = []
    for parte in R._EN_LINEA.split(str("" if text is None else text)):           # noqa: SLF001
        if not parte:
            continue
        m = R._ENLACE.fullmatch(parte)                                           # noqa: SLF001
        if m:
            out.append(f"#link({lit(m.group(2))})[#text({lit(m.group(1))})]")
        elif parte.startswith("**") and parte.endswith("**") and len(parte) > 4:
            out.append(f"#strong[#text({lit(parte[2:-2])})]")
        elif parte.startswith("*") and parte.endswith("*") and len(parte) > 2:
            out.append(f"#emph[#text({lit(parte[1:-1])})]")
        elif parte.startswith("`") and parte.endswith("`") and len(parte) > 2:
            out.append(f"#raw({lit(parte[1:-1])})")
        else:
            out.append(f"#text({lit(parte)})")
    return "".join(out)


def _list(b: dict) -> str:
    """Lista anidada: cada nivel es un `list`/`enum` dentro del elemento anterior."""
    fn = "enum" if b.get("ordered") else "list"
    items = [(R.item_text(i) if isinstance(i, dict) else i, int(i.get("level", 0) or 0) if isinstance(i, dict) else 0) for i in b.get("items", [])]

    def nivel(i: int, lv: int) -> tuple[str, int]:
        hijos = []
        while i < len(items) and items[i][1] >= lv:
            txt, i = _inline(items[i][0]), i + 1
            if i < len(items) and items[i][1] > lv:
                sub, i = nivel(i, items[i][1])
                txt += sub
            hijos.append(f"[{txt}]")
        return f"#{fn}({', '.join(hijos)})", i
    out, i = "", 0
    while i < len(items):
        s, i = nivel(i, items[i][1])
        out += s
    return out


_TYPST = """#set document(title: %(title)s, author: ())
#set page(paper: "a4", margin: (x: 2.4cm, top: 2.6cm, bottom: 2.4cm), fill: ds.at("background"), numbering: none, footer: context {
  let n = counter(page).get().first()
  if %(numbers)s and not (%(cover)s and here().page() == 1) {
    set text(size: sizes.caption, fill: ds.at("muted"))
    line(length: 100%%, stroke: 0.5pt + ds.at("border"))
    grid(columns: (1fr, auto), %(foot)s, str(n))
  }
})
#set par(justify: false, leading: 0.72em, spacing: 1.15em)
#set list(marker: text(fill: ds.at("primary"))[•], indent: 0.4em, spacing: 0.8em)
#set enum(indent: 0.4em, spacing: 0.8em)
#show heading: set block(above: 1.7em, below: 0.8em, sticky: true)
#show heading.where(level: 1): set text(size: sizes.h2, fill: ds.at("primary"))
#show heading.where(level: 2): set text(size: sizes.h3)
#show heading.where(level: 3): set text(size: sizes.body * 1.1)
#show raw.where(block: true): it => block(width: 100%%, fill: ds.at("surface"), inset: 10pt, radius: radius, text(size: 0.86em, it))
#show outline.entry.where(level: 1): set text(weight: "bold")
#set footnote.entry(separator: line(length: 30%%, stroke: 0.5pt + ds.at("border")))
#show footnote.entry: set text(size: sizes.caption)
#show figure.caption: set text(size: sizes.caption, fill: ds.at("muted"))
#let nota(borde, fondo, texto, cuerpo) = block(width: 100%%, fill: rgb(fondo), stroke: (left: 3pt + rgb(borde)), inset: (x: 12pt, y: 10pt), above: 1.4em, below: 1.4em, breakable: true, text(fill: rgb(texto), cuerpo))
#let tabla(cols, num, cabecera, ..celdas) = block(width: 100%%, breakable: celdas.pos().len() > 10, above: 1.4em, below: 1.4em, {
  set text(size: 0.92em)
  table(columns: cols, inset: (x: 7pt, y: 6pt), stroke: none, align: (x, y) => if num.at(x) { right } else { left },
    fill: (x, y) => if y == 0 and cabecera.len() > 0 { ds.at("primary") } else if calc.even(y) { ds.at("surface") },
    ..if cabecera.len() > 0 { (table.header(..cabecera.map(c => text(fill: ds.at("on-primary"), strong(c)))), table.hline(stroke: 1.2pt + ds.at("primary"))) },
    ..celdas.pos().flatten().map(c => table.cell(stroke: (bottom: 0.5pt + ds.at("border")), c)))
})
"""


def to_typst_source(spec: dict, st: Style, base_dir: Path | None = None) -> tuple[str, dict[str, bytes]]:
    lang, files = _lang(spec), {}
    blocks = spec["blocks"]
    heads = [b for b in blocks if b["type"] == "heading"]
    intro = _intro(spec) if spec.get("cover") and spec.get("show_title", True) else []
    portada = bool(spec.get("cover") and spec.get("show_title", True))
    notas: dict[str, list[str]] = {}
    for b in blocks:
        if b["type"] == "footnote" and b.get("source"):
            notas.setdefault(b["source"], []).append(b.get("text", ""))
    propios = {b.get("id") for b in blocks if b["type"] in ("heading", "paragraph", "callout")}
    out = [to_typst(st), f'#set text(lang: "{lang}", hyphenate: false)\n', _TYPST % {"title": lit(spec.get("title", "")), "numbers": "true" if spec.get("page_numbers", True) else "false",
                                                                "cover": "true" if portada else "false", "foot": f"text({lit(spec.get('title', ''))})"}]
    if portada:
        logo = ""
        if st.logo:
            files["logo." + st.logo[11:st.logo.index(";")]] = base64.b64decode(st.logo.split(",", 1)[1])
            logo = f'#place(top + left, image("{next(iter(files))}", height: 1.1cm))'
        d = scene.deep(st)
        files["portada.svg"] = svg_from_board(cover_board(spec, st, text=False)).encode()
        out.append(f'#page(fill: rgb("{d["bg"]}"), footer: none, background: image("portada.svg", width: 100%, height: 100%, alt: ""))[{logo}#v(3.4cm)#line(length: 2.6cm, stroke: 4pt + rgb("{d["mark"]}"))#v(0.9em)'
                   f'#par(leading: 0.55em, text(font: font-heading, size: 38pt, weight: "bold", fill: rgb("{d["ink"]}"), {lit(spec.get("title", ""))}))'
                   + "".join(f'#v(0.7em)#block(width: 78%, text(size: sizes.h3 * 1.1, fill: rgb("{d["soft"]}"))[{_inline(b.get("text"))}])' for b in intro) + "]\n")
    elif spec.get("show_title", True):
        out.append(f'#block(below: 1.4em, par(leading: 0.42em, text(font: font-heading, size: sizes.h1, weight: "bold", {lit(spec.get("title", ""))})))\n')
    indice = f'#outline(title: [#text({lit(INDEX.get(lang, INDEX["en"]))})], depth: 3, indent: 1.2em)\n'
    if portada and len(heads) >= 3 and not any(b["type"] == "toc" for b in blocks):
        out.append(indice + "#pagebreak()\n")
    for k, b in enumerate(blocks):
        if k < len(intro):
            continue
        t = b["type"]
        pies = "".join(f"#footnote[{_inline(x)}]" for x in notas.get(b.get("id"), ())) if b.get("id") in propios else ""
        if t == "heading":
            out.append(f"#heading(level: {min(3, max(1, int(b.get('level', 1))))})[{_inline(b.get('text'))}{pies}]\n")
        elif t == "paragraph":
            if str(b.get("text", "")).strip() or pies:
                out.append(f"#par[{_inline(b.get('text'))}{pies}]\n")
        elif t == "callout":
            borde, fondo, texto = tone_colors(st, b.get("tone", "info"))
            out.append(f'#nota("{borde}", "{fondo}", "{texto}")[{_inline(b.get("text"))}{pies}]\n')
        elif t == "code":
            out.append(f"#raw({lit(b.get('text', ''))}, block: true, lang: {lit(re.sub(r'[^A-Za-z0-9+#-]', '', b.get('language', '') or 'txt'))})\n")
        elif t == "list":
            out.append(_list(b) + "\n")
        elif t == "table":
            head, rows = [str(h) for h in b.get("header") or []], [["" if v is None else str(v) for v in r] for r in b.get("rows") or []]
            n = max([len(head), *(len(r) for r in rows)], default=0)
            if n:
                num = [any(len(r) > j and r[j] for r in rows) and all(len(r) <= j or not r[j] or scene._bp.number(r[j]) is not None for r in rows) for j in range(n)]     # noqa: SLF001
                largo = [max([len(r[j]) for r in [head, *rows] if len(r) > j], default=1) for j in range(n)]
                cols = "(" + ", ".join("auto" if x <= 14 and not all(y <= 14 for y in largo) else "1fr" for x in largo) + ",)"
                celda = lambda v: f"[{_inline(v)}]"                                # noqa: E731
                out.append(f"#tabla({cols}, ({', '.join('true' if x else 'false' for x in num)},), (" + "".join(celda(h) + ", " for h in (head + [""] * (n - len(head)) if head else [])) + "), "
                           + ", ".join("(" + "".join(celda(v) + ", " for v in r + [""] * (n - len(r))) + ")" for r in rows) + ")\n")
        elif t == "chart":
            nombre = f"grafico{k}.svg"
            files[nombre] = svg_from_board(scene.chart_board(b["chart"], st, lang=lang)).replace("Helvetica, Arial, sans-serif", "Work Sans").encode()
            out.append(f'#block(width: 100%, breakable: false, above: 1.4em, below: 1.4em)[' + (f"#strong[{_inline(b['text'])}]#v(0.2em)" if b.get("text") else "") + f'#image("{nombre}", width: 100%, alt: {lit(chart_alt(b))})]\n')
        elif t == "image":
            f = R._asset_inside(base_dir, str(b.get("path", ""))) if base_dir else None      # noqa: SLF001
            if f is not None and f.is_file():
                img = _portable(f)
                if img:
                    nombre = f"img{k}.png" if img[:4] == b"\x89PNG" else f"img{k}.jpg"
                    files[nombre] = img
                    out.append(f'#figure(image("{nombre}", width: auto, height: auto, fit: "contain", alt: {lit(b.get("alt", ""))}), numbering: none, caption: ' + (f"[{_inline(b['alt'])}]" if b.get("alt") else "none") + ")\n")
        elif t == "page_break":
            out.append("#pagebreak(weak: true)\n")
        elif t == "toc":
            out.append(indice)
        elif t == "footnote" and b.get("source") not in propios:
            out.append(f'#par(text(size: sizes.caption)[{_inline(b.get("text"))}])\n')
    return "".join(out), files


def _portable(f: Path) -> bytes | None:
    """PNG o JPEG listo para Typst, con tope de tamaño."""
    from PIL import Image
    try:
        with Image.open(f) as im:
            if im.format in ("PNG", "JPEG") and max(im.size) <= 4000:
                return f.read_bytes()
            im.thumbnail((3000, 3000))
            b = io.BytesIO()
            im.convert("RGBA").save(b, "PNG")
            return b.getvalue()
    except (OSError, ValueError, Image.DecompressionBombError):
        return None
