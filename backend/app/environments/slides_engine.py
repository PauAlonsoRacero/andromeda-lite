"""slides_engine.py — presentaciones con tema: un PPTX nativo que sale de la misma geometría que el visor, el PDF y las comprobaciones.

Cada diapositiva es una `scene.Scene`: los gráficos, tablas y listas entran como objetos de PowerPoint editables y el resto como formas y textos.
Los colores y las fuentes son los del TEMA del archivo (accent1…6, títulos y cuerpo): cambiar el tema en PowerPoint cambia toda la
presentación, iconos incluidos. `items` = [{"section": datos de la sección, "notes": str}]."""
from __future__ import annotations

import base64
import io
import re
import zipfile

from lxml import etree

from app.environments import office_chart, scene
from app.environments.color import hex6
from app.environments.design_system import Style, office_font, to_office
from app.environments.layers import paint_pdf, path_points, primitives, svg_from_board

EMU = 9525                                              # 1 px (1/96") = 9525 EMU
A = office_chart.A


def compose_all(items: list[dict], st: Style, *, lang: str = "es", footer: str = "") -> list[scene.Scene]:
    out = []
    for n, it in enumerate(items, 1):
        s = it["section"]
        portada = s.get("layout_id") in ("hero", "quote_full")
        out.append(scene.compose(s, st, lang=lang, footer="" if portada else footer, page="" if n == 1 and portada else str(n), id=f"s{n}"))
    return out


# ── tema del archivo ──
def _write_theme(prs, st: Style, name: str) -> dict[str, str]:
    """Escribe la paleta y las fuentes en `theme1.xml` del patrón. Devuelve {color hex: nombre en el tema}."""
    off = to_office(st)
    master = prs.slide_master
    parte = next(r.target_part for r in master.part.rels.values() if r.reltype.endswith("/theme"))
    root = etree.fromstring(parte.blob, etree.XMLParser(resolve_entities=False, no_network=True))
    root.set("name", name)
    sch = root.find(f".//{{{A}}}clrScheme")
    sch.set("name", name)
    for k, v in off["scheme"].items():
        e = sch.find(f"{{{A}}}{k}")
        for c in list(e):
            e.remove(c)
        etree.SubElement(e, f"{{{A}}}srgbClr", val=v)
    fs = root.find(f".//{{{A}}}fontScheme")
    fs.set("name", name)
    for tag, role in (("majorFont", "heading"), ("minorFont", "body")):
        fs.find(f"{{{A}}}{tag}/{{{A}}}latin").set("typeface", off["fonts"][role])
    parte._blob = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)      # noqa: SLF001
    mapa = master._element.find("{http://schemas.openxmlformats.org/presentationml/2006/main}clrMap")   # noqa: SLF001
    if st.dark:                                          # en un tema oscuro el fondo es dk1 y el texto lt1
        for a, b in (("bg1", "dk1"), ("tx1", "lt1"), ("bg2", "dk2"), ("tx2", "lt2")):
            mapa.set(a, b)
    out: dict[str, str] = {}
    for k in ("bg1", "tx1", "bg2", "tx2"):
        out.setdefault("#" + off["scheme"][mapa.get(k)].lower(), k)
    for i in range(1, 7):
        out.setdefault("#" + off["scheme"][f"accent{i}"].lower(), f"accent{i}")
    return out


class _Pptx:
    def __init__(self, st: Style, title: str):
        from pptx import Presentation
        self.st, self.prs, self.own = st, Presentation(), None
        self.prs.slide_width, self.prs.slide_height = scene.W * EMU, scene.H * EMU
        self.names = _write_theme(self.prs, st, st.name)
        bg = self.prs.slide_master.background.fill
        bg.solid()
        self.color(bg.fore_color, st.colors["background"])
        self.prs.core_properties.title = title

    # ── colores: del tema si están en él ──
    def color(self, c, value: str) -> None:
        from pptx.dml.color import RGBColor
        from pptx.enum.dml import MSO_THEME_COLOR as T
        h = hex6(value) or "#000000"
        n = self.names.get(h)
        if n:
            c.theme_color = {"bg1": T.BACKGROUND_1, "tx1": T.TEXT_1, "bg2": T.BACKGROUND_2, "tx2": T.TEXT_2}.get(n) or getattr(T, n.upper().replace("ACCENT", "ACCENT_"))
        else:
            c.rgb = RGBColor.from_string(h[1:].upper())

    def fill(self, sh, value) -> None:
        if value in (None, "none"):
            sh.fill.background()
        else:
            sh.fill.solid()
            self.color(sh.fill.fore_color, value)

    def stroke(self, sh, value, width) -> None:
        if value in (None, "none") or not width:
            sh.line.fill.background()
        else:
            sh.line.width = int(width * EMU)
            self.color(sh.line.color, value)

    def font(self, f, *, size: float, color: str, bold: bool, role: str) -> None:
        from pptx.util import Pt
        f.size, f.bold = Pt(round(size * 0.75, 1)), bold
        self.color(f.color, color)
        f.name = "+mj-lt" if role == "heading" else office_font(self.st, "mono") if role == "mono" else "+mn-lt"

    # ── piezas ──
    def text(self, sl, ly: dict, role: str, holder=None) -> None:
        from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
        x, y, w, h = (int(ly[k] * EMU) for k in ("x", "y", "w", "h"))
        sh = holder if holder is not None else sl.shapes.add_textbox(x, y, w, h)
        sh.left, sh.top, sh.width, sh.height = x, y, w, h
        tf = sh.text_frame
        tf.word_wrap = True
        tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
        tf.vertical_anchor = MSO_ANCHOR.MIDDLE if ly.get("name") in ("puntos", "orden") else MSO_ANCHOR.TOP     # índice: si PowerPoint parte en menos líneas, sigue junto a su número
        p = tf.paragraphs[0]
        p.text = " ".join(str(ly["text"]).split("\n"))       # las líneas las parte PowerPoint: el texto queda entero y editable
        p.alignment = {"left": PP_ALIGN.LEFT, "center": PP_ALIGN.CENTER, "right": PP_ALIGN.RIGHT}[ly.get("align", "left")]
        p.line_spacing = 1.0
        self.font(p.font, size=ly["fontSize"], color=ly.get("color", "#111111"), bold=ly.get("fontWeight") == "bold", role=role)
        sh.name = ly.get("name") or ly["id"]

    def layer(self, sl, ly: dict, role: str, holder=None) -> None:
        from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
        t = ly["type"]
        x, y, w, h = (int(round(ly[k] * EMU)) for k in ("x", "y", "w", "h"))
        if t == "text":
            self.text(sl, ly, role, holder)
            return
        if t == "line":
            sh = sl.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, x, y, x + w, y + h)
            for e in sh._element.findall("{http://schemas.openxmlformats.org/presentationml/2006/main}style"):      # noqa: SLF001
                sh._element.remove(e)                                  # noqa: SLF001 — el estilo por defecto le pone sombra
            sh.line.width = int(float(ly.get("strokeWidth", 1)) * EMU)
            self.color(sh.line.color, ly.get("stroke") or ly.get("fill") or "#111111")
        elif t == "image":
            sh = sl.shapes.add_picture(io.BytesIO(_png(ly["src"])), x, y)
            k = max(w / sh.width, h / sh.height)                       # se recorta como en el lienzo, sin deformar
            cx, cy = (1 - w / (sh.width * k)) / 2, (1 - h / (sh.height * k)) / 2
            sh.crop_left = sh.crop_right = max(0, cx)
            sh.crop_top = sh.crop_bottom = max(0, cy)
            sh.width, sh.height = w, h
        elif t == "path":
            pts = [(int(a * EMU), int(b * EMU)) for a, b in path_points(ly)]
            if len(pts) < 2:
                return
            fb = sl.shapes.build_freeform(*pts[0])
            fb.add_line_segments(pts[1:], close=bool(ly.get("closed")))
            sh = fb.convert_to_shape()
            self.flat(sh)
            self.fill(sh, ly.get("fill") if ly.get("closed") else None)
            self.stroke(sh, ly.get("stroke"), float(ly.get("strokeWidth", 2)))
        else:
            sh = sl.shapes.add_shape({"rect": MSO_SHAPE.ROUNDED_RECTANGLE if ly.get("radius") else MSO_SHAPE.RECTANGLE, "ellipse": MSO_SHAPE.OVAL}[t], x, y, max(1, w), max(1, h))
            if ly.get("radius"):
                sh.adjustments[0] = min(0.5, float(ly["radius"]) / max(1, min(ly["w"], ly["h"])))
            self.flat(sh)
            self.fill(sh, ly.get("fill"))
            self.stroke(sh, ly.get("stroke"), float(ly.get("strokeWidth", 0) or 0))
        if ly.get("rotation"):
            sh.rotation = float(ly["rotation"])
        sh.name = ly.get("name") or ly["id"]

    @staticmethod
    def flat(sh) -> None:
        """Sin sombra: no basta con vaciar los efectos, LibreOffice sigue dibujando la del tema si la forma la cita."""
        sh.shadow.inherit = False
        for ref in sh._element.iter("{http://schemas.openxmlformats.org/drawingml/2006/main}effectRef"):      # noqa: SLF001
            ref.set("idx", "0")

    def native(self, sl, n: dict) -> None:
        from pptx.enum.text import PP_ALIGN
        from pptx.util import Pt
        x, y, w, h = (int(n[k] * EMU) for k in ("x", "y", "w", "h"))
        if n["kind"] == "chart":
            g = sl.shapes.add_chart(office_chart.kind(n["data"]), x, y, w, h, office_chart.data(n["data"]))
            office_chart.paint(g.chart, self.st, round(n["size"] * 0.75, 1), themed=self.own is None)
            g.name = "Gráfico"
        elif n["kind"] == "list":
            sh = sl.shapes.add_textbox(x, y, w, h)
            sh.name = "Lista"
            tf = sh.text_frame
            tf.word_wrap = True
            tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
            for i, t in enumerate(n["data"]):
                p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
                p.text = t
                lk = n["look"]
                p.line_spacing, p.space_after = 1.0, Pt(n["size"] * 0.75 * lk["gap"])
                p.alignment = {"left": PP_ALIGN.LEFT, "center": PP_ALIGN.CENTER, "right": PP_ALIGN.RIGHT}[lk["align"]]
                self.font(p.font, size=n["size"], color=lk["color"], bold=lk["bold"], role=lk["role"])
                ppr = p._p.get_or_add_pPr()                                    # noqa: SLF001
                s = int(0.9 * n["size"] * EMU)
                ppr.set("marL", str(s))
                ppr.set("indent", str(-s))
                marca = [etree.Element(f"{{{A}}}buClr"), etree.Element(f"{{{A}}}buFont", typeface="Arial"), etree.Element(f"{{{A}}}buChar", char="•")]
                etree.SubElement(marca[0], f"{{{A}}}schemeClr", val="accent1")
                fin = next((e for e in ppr if etree.QName(e).localname in ("tabLst", "defRPr", "extLst")), None)
                for e in marca:
                    ppr.append(e) if fin is None else fin.addprevious(e)
        else:
            self.table(sl, n, x, y, w, h)

    def table(self, sl, n: dict, x, y, w, h) -> None:
        from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
        d, st = n["data"], self.st
        head = [d["header"]] if any(d["header"]) else []
        filas = head + d["rows"]
        ncol = len(n["widths"])
        g = sl.shapes.add_table(len(filas), ncol, x, y, w, h)
        g.name = "Tabla"
        t = g.table
        pr = t._tbl.tblPr                                                      # noqa: SLF001
        for e in list(pr):                                                     # sin el estilo azul de PowerPoint: bordes y fondos, los del tema
            pr.remove(e)
        t.horz_banding, t.first_row = False, bool(head)
        etree.SubElement(pr, f"{{{A}}}tableStyleId").text = "{2D5ABB26-0587-4C30-8999-92F81FD0307C}"
        for j, a in enumerate(n["widths"]):
            t.columns[j].width = int(a * EMU)
        for i, (r, a) in enumerate(zip(filas, n["heights"], strict=True)):
            t.rows[i].height = int(a * EMU)
            for j in range(ncol):
                c = t.cell(i, j)
                cab = bool(head) and i == 0
                c.vertical_anchor = MSO_ANCHOR.MIDDLE
                c.margin_left = c.margin_right = int(n["size"] * 0.5 * EMU)
                c.margin_top = c.margin_bottom = int(n["size"] * 0.25 * EMU)
                p = c.text_frame.paragraphs[0]
                p.text = r[j] if j < len(r) else ""
                p.alignment = PP_ALIGN.RIGHT if n["numeric"][j] else PP_ALIGN.LEFT
                self.font(p.font, size=n["size"], color=st.colors["on-primary" if cab else "text"], bold=cab, role="body")
                self.border(c, "primary" if cab else "border", 2 if cab else 1)
                if cab or (i % 2 == 0) == bool(head):
                    c.fill.solid()
                    self.color(c.fill.fore_color, st.colors["primary" if cab else "surface"])
                else:
                    c.fill.background()

    def border(self, cell, color: str, px: float) -> None:
        tc = cell._tc.get_or_add_tcPr()                                        # noqa: SLF001
        ln = etree.Element(f"{{{A}}}lnB", w=str(int(px * EMU)))
        f = etree.SubElement(ln, f"{{{A}}}solidFill")
        n = self.names.get(self.st.colors[color])
        etree.SubElement(f, f"{{{A}}}{'schemeClr' if n else 'srgbClr'}", val=n or self.st.colors[color][1:].upper())
        tc.insert(0, ln)

    def slide(self, sc: scene.Scene, notes: str) -> None:
        board = sc.board
        titulo = next((ly for ly in board["layers"] if ly["name"] == "titulo"), None)
        lay = self.prs.slide_layouts[5 if titulo else 6]                       # «Solo título»: el título existe para el esquema y los lectores de pantalla
        sl = self.prs.slides.add_slide(lay)
        if (hex6(board["background"]) or "") != hex6(self.st.colors["background"]):      # portada, separador o cita a sangre
            sl.background.fill.solid()
            self.color(sl.background.fill.fore_color, board["background"])
        base = self.st
        self.st, self.own = sc.style or base, sc.style                                             # con fondo propio, sus tablas y gráficos van con los colores que se leen encima
        nativos = {i: k for k, n in enumerate(sc.natives) for i in n["layers"]}
        puestos: set[int] = set()
        for ly in board["layers"]:
            k = nativos.get(ly["id"])
            if k is not None:
                if k not in puestos:
                    puestos.add(k)
                    self.native(sl, sc.natives[k])
                continue
            if ly is titulo:                                                   # el hueco del título nace al fondo: sube a su sitio, por encima del panel
                sl.shapes._spTree.append(sl.shapes.title._element)              # noqa: SLF001
            for p in primitives([ly]):
                self.layer(sl, p, sc.roles.get(ly["id"], "body"), sl.shapes.title if ly is titulo else None)
        self.st, self.own = base, None
        if notes:
            sl.notes_slide.notes_text_frame.text = notes


def _png(src: str) -> bytes:
    raw = base64.b64decode(src.split(",", 1)[1])
    if src.startswith(("data:image/png", "data:image/jpeg", "data:image/gif")):
        return raw
    from PIL import Image
    b = io.BytesIO()
    Image.open(io.BytesIO(raw)).convert("RGBA").save(b, "PNG")
    return b.getvalue()


# ── salidas ──
def to_pptx(items: list[dict], st: Style, *, title: str, lang: str = "es", footer: str = "") -> bytes:
    d = _Pptx(st, title)
    for sc, it in zip(compose_all(items, st, lang=lang, footer=footer), items, strict=True):
        d.slide(sc, str(it.get("notes") or ""))
    b = io.BytesIO()
    d.prs.save(b)
    return b.getvalue()


def to_pdf(items: list[dict], st: Style, *, title: str, lang: str = "es", footer: str = "") -> bytes:
    from reportlab.pdfgen import canvas
    b = io.BytesIO()
    c = canvas.Canvas(b, pagesize=(scene.W * 0.75, scene.H * 0.75))
    c.setTitle(title)
    for i, (sc, it) in enumerate(zip(compose_all(items, st, lang=lang, footer=footer), items, strict=True)):
        c.bookmarkPage(f"s{i}")
        c.addOutlineEntry(str(it["section"].get("title") or it["section"].get("author") or i + 1), f"s{i}")
        paint_pdf(c, sc.board)
        c.showPage()
    c.save()
    return b.getvalue()


def to_svgs(items: list[dict], st: Style, *, lang: str = "es", footer: str = "") -> list[str]:
    return [svg_from_board(sc.board) for sc in compose_all(items, st, lang=lang, footer=footer)]


# ── comprobaciones sobre el archivo ──
_SLIDE = re.compile(r"^ppt/slides/slide(\d+)\.xml$")


def slide_parts(data: bytes) -> dict[int, bytes]:
    """{número: XML de la diapositiva con los datos de sus gráficos}. Dos archivos con la misma diapositiva dan lo mismo."""
    out = {}
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        nombres = set(z.namelist())
        for n in sorted(nombres):
            m = _SLIDE.match(n)
            if not m:
                continue
            x = z.read(n)
            rel = f"ppt/slides/_rels/slide{m.group(1)}.xml.rels"
            if rel in nombres:
                for r in etree.fromstring(z.read(rel), etree.XMLParser(resolve_entities=False, no_network=True)):
                    t = r.get("Target", "")
                    if "/charts/" in t or "/media/" in t or "/notesSlides/" in t:
                        x += z.read("ppt/" + t.removeprefix("../") if t.startswith("..") else t[1:])
            out[int(m.group(1))] = x
    return out


def problems(data: bytes) -> list[str]:
    """Lo que haría que PowerPoint pidiera «reparar»: XML roto, relaciones sin destino, partes sin tipo, ids repetidos o gráficos sin su libro."""
    out = []
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        if z.testzip():
            return ["el archivo está dañado"]
        nombres = set(z.namelist())
        xml = {}
        for n in nombres:
            if n.endswith((".xml", ".rels")):
                try:
                    xml[n] = etree.fromstring(z.read(n), etree.XMLParser(resolve_entities=False, no_network=True))
                except etree.XMLSyntaxError:
                    out.append(f"{n}: XML no válido")
        import posixpath
        ct = xml.get("[Content_Types].xml")
        partes = {e.get("PartName") for e in ct if e.get("PartName")} if ct is not None else set()
        exts = {e.get("Extension", "").lower() for e in ct if e.get("Extension")} if ct is not None else set()
        for n in nombres:
            if n != "[Content_Types].xml" and "/" + n not in partes and n.rsplit(".", 1)[-1].lower() not in exts:
                out.append(f"{n}: sin tipo de contenido")
        for n, r in xml.items():
            if n.endswith(".rels"):
                base = posixpath.dirname(posixpath.dirname(n))
                for e in r:
                    if e.get("TargetMode") != "External":
                        t = e.get("Target", "")
                        d = t[1:] if t.startswith("/") else posixpath.normpath(posixpath.join(base, t))
                        if d not in nombres:
                            out.append(f"{n}: falta {d}")
            elif _SLIDE.match(n):
                ids = [e.get("id") for e in r.iter("{http://schemas.openxmlformats.org/presentationml/2006/main}cNvPr")]
                if len(ids) != len(set(ids)):
                    out.append(f"{n}: ids repetidos")
            elif office_chart.CHART_PART.match(n):
                rel = xml.get(n.replace("charts/", "charts/_rels/") + ".rels")
                libro = next((e.get("Target") for e in rel if e.get("Type", "").endswith("/package")), None) if rel is not None else None
                ruta = "ppt/" + (libro or "").removeprefix("../")
                if ruta not in nombres:
                    out.append(f"{n}: sin su libro de datos")
                else:
                    out += [f"{n}: {p}" for p in office_chart.problems(z.read(n), z.read(ruta))]
    return out
