"""slide_pdf.py — ART2-002: PDF de presentaciones SIN pérdida silenciosa de contenido.

Antes `_pdf()` dibujaba con `drawString` (sin ajuste de línea), recortaba (título 70, línea 110, columna 55, celda 24, tabla 12 filas), no
dibujaba el layout `chart` y no paginaba. Ahora:
  · ajuste de línea real (palabras largas se parten) y tamaño adaptativo (de grande a un mínimo legible);
  · lo que no cabe al tamaño mínimo PASA A OTRA PÁGINA (viñetas, columnas, filas de tabla con cabecera repetida) y se declara;
  · `chart` se dibuja con reportlab.graphics (barras, líneas, circular);
  · se REABRE el PDF, se extrae el texto de cada página y se comprueba que todo el texto de la diapositiva está. Si falta algo: ExportError.
Sin dependencias nuevas (reportlab y pypdf ya son del proyecto). El contenido es no confiable: solo se dibuja texto y gráficos de datos.
"""
from __future__ import annotations

import io
from pathlib import Path

from app.artifacts import export_map
from app.artifacts.kinds import ExportError
from app.docspec.pipeline import render as _r

LAYOUT_FIELDS = export_map.LAYOUT_FIELDS
PALETTE = ["#3B5BDB", "#F08C00", "#2F9E44", "#C92A2A", "#7048E8", "#0B7285"]
MX, TOP, BOTTOM = 50.0, 40.0, 44.0
LEAD = 1.25


def wrap(text: str, font: str, size: float, width: float) -> list[str]:
    """Ajuste de línea por palabras; una palabra más ancha que la línea se parte por caracteres (nunca se corta ni se pierde)."""
    sw = _r.pdf_width
    lines: list[str] = []
    for para in str(text).split("\n"):
        cur = ""
        for word in para.split(" "):
            cand = word if not cur else cur + " " + word
            if sw(cand, font, size) <= width:
                cur = cand
                continue
            if cur:
                lines.append(cur)
                cur = ""
            while len(word) > 1 and sw(word, font, size) > width:
                k = len(word)
                while k > 1 and sw(word[:k], font, size) > width:
                    k -= 1
                lines.append(word[:k])
                word = word[k:]
            cur = word
        lines.append(cur)
    return lines


def fit_size(text: str, font: str, smax: int, smin: int, width: float, max_lines: int) -> tuple[int, list[str]]:
    """Mayor tamaño (smax→smin) con el que `text` cabe en `max_lines` líneas; si ninguno, el mínimo (el llamador declara o pagina)."""
    for size in range(smax, smin - 1, -1):
        ln = wrap(text, font, size, width)
        if len(ln) <= max_lines:
            return size, ln
    return smin, wrap(text, font, smin, width)


class _Deck:
    def __init__(self, spec: dict, assets_dir: Path | None):
        from reportlab.lib.colors import HexColor
        from reportlab.lib.pagesizes import A4, landscape
        from reportlab.pdfgen import canvas

        self.spec, self.assets = spec, assets_dir
        self.th = {**{"primary": "#3B5BDB", "background": "#FFFFFF", "text": "#1F2937"}, **{k: v for k, v in (spec.get("theme") or {}).items() if k != "master"}}
        self.W, self.H = landscape(A4)
        self.buf = io.BytesIO()
        self.c = canvas.Canvas(self.buf, pagesize=landscape(A4))
        self.c.setTitle(str(spec.get("title", ""))[:200])
        self.hex = HexColor
        every = " ".join(export_map.source_texts("slides", spec)) + str(spec.get("title", ""))
        self.font, self.bold = _r.pdf_fonts(every)          # latino; el CJK va por tramos (`_r.pdf_runs`)
        self.cjk = bool(_r._CJK_RUN.search(every))
        self.total = len(spec["slides"])
        self.warnings: list[str] = _r.aviso_glifos([every])
        self.reductions: list[str] = []
        self.pages: list[int] = []                    # índice de diapositiva de cada página
        self.master = _r.resolve_master(spec.get("theme"))

    # ── página ──
    def page(self, si: int, s: dict, cont: bool = False) -> float:
        """Abre una página (fondo, patrón maestro, título) y devuelve la Y donde empieza el contenido."""
        c, W, H = self.c, self.W, self.H
        if self.pages:
            c.showPage()
        self.pages.append(si)
        c.setFillColor(self.hex(self.th["background"]))
        c.rect(0, 0, W, H, fill=1, stroke=0)
        c.setFillColor(self.hex(self.th["primary"]))
        bar = self.master["bar"]
        if bar == "top":
            c.rect(0, H - 10, W, 10, fill=1, stroke=0)
        elif bar == "left":
            c.rect(0, 0, 14, H, fill=1, stroke=0)
        elif bar == "bottom":
            c.rect(0, 0, W, 10, fill=1, stroke=0)
        foot = _r.master_footer(self.spec, s, si + 1, self.total)
        if foot:
            c.setFillColor(self.hex(self.th["text"]))
            _r.pdf_draw(c, MX, 22, foot, self.font, 9)
        title = s.get("title", "") + (" (cont.)" if cont else "")
        width = W - 2 * MX
        if s["layout"] in ("title", "section"):
            size, ln = fit_size(title, self.bold, 40, 20, width, 4)
            if size < 40:
                self.reductions.append(f"diapositiva {si + 1}: título reducido de 40 a {size} pt")
            y = H * 0.62
            self._lines(ln, MX, y, size, self.bold, self.th["primary"])
            return y - len(ln) * size * LEAD - 12
        size, ln = fit_size(title, self.bold, 28, 16, width, 3)
        if size < 28:
            self.reductions.append(f"diapositiva {si + 1}: título reducido de 28 a {size} pt")
        y = H - TOP - size
        self._lines(ln, MX, y, size, self.bold, self.th["primary"])
        return y - (len(ln) - 1) * size * LEAD - size * LEAD - 14

    def _lines(self, lines: list[str], x: float, y: float, size: float, font: str, color: str) -> float:
        self.c.setFillColor(self.hex(color))
        for ln in lines:
            _r.pdf_draw(self.c, x, y, ln, font, size)
            y -= size * LEAD
        return y

    # ── listas con paginación ──
    def bullet_list(self, si: int, s: dict, items: list[str], x: float, width: float, y0: float, smax: int, bullet: bool = True,
                    cont_title: bool = True) -> None:
        """Dibuja `items`. Si al tamaño mínimo no caben, continúa en páginas nuevas (declarado)."""
        smin = 12
        avail = y0 - BOTTOM
        indent = 16 if bullet else 0
        size = smax
        while size > smin:
            tot = sum(len(wrap(i, self.font, size, width - indent)) * size * LEAD for i in items) + 0.4 * size * max(0, len(items) - 1)
            if tot <= avail:
                break
            size -= 1
        if size < smax:
            self.reductions.append(f"diapositiva {si + 1}: texto reducido de {smax} a {size} pt")
        y = y0
        self.c.setFillColor(self.hex(self.th["text"]))
        for n, it in enumerate(items):
            ln = wrap(it, self.font, size, width - indent)
            for k, line in enumerate(ln):
                if y - size < BOTTOM:                                           # no cabe: página de continuación (declarada)
                    y = self.page(si, s, cont=True)
                    self.warnings.append(f"diapositiva {si + 1}: no cabía en una página, continúa en otra")
                    self.c.setFillColor(self.hex(self.th["text"]))
                if k == 0 and bullet:
                    _r.pdf_draw(self.c, x, y - size, "•", self.font, size)
                _r.pdf_draw(self.c, x + indent, y - size, line, self.font, size)
                y -= size * LEAD
            y -= 0.4 * size

    def two_columns(self, si: int, s: dict, y0: float) -> None:
        colw = (self.W - 2 * MX - 30) / 2
        left, right = list(s.get("left") or []), list(s.get("right") or [])
        # mismo tamaño en las dos columnas; si no caben, se paginan las dos a la vez (fila a fila de página)
        size = 20
        smin = 12
        avail = y0 - BOTTOM

        def height(items, sz):
            return sum(len(wrap(i, self.font, sz, colw - 16)) * sz * LEAD for i in items) + 0.4 * sz * max(0, len(items) - 1)
        while size > smin and max(height(left, size), height(right, size)) > avail:
            size -= 1
        if size < 20:
            self.reductions.append(f"diapositiva {si + 1}: texto reducido de 20 a {size} pt")
        pos = [0, 0]
        first = True
        while first or pos[0] < len(left) or pos[1] < len(right):
            if not first:
                y0 = self.page(si, s, cont=True)
                self.warnings.append(f"diapositiva {si + 1}: no cabía en una página, continúa en otra")
            first = False
            for col, (items, x) in enumerate(((left, MX), (right, MX + colw + 30))):
                y = y0
                self.c.setFillColor(self.hex(self.th["text"]))
                while pos[col] < len(items):
                    ln = wrap(items[pos[col]], self.font, size, colw - 16)
                    need = len(ln) * size * LEAD
                    if y - need < BOTTOM and y != y0:
                        break
                    for k, line in enumerate(ln):
                        if k == 0:
                            _r.pdf_draw(self.c, x, y - size, "•", self.font, size)
                        _r.pdf_draw(self.c, x + 16, y - size, line, self.font, size)
                        y -= size * LEAD
                    y -= 0.4 * size
                    pos[col] += 1

    def quote(self, si: int, s: dict, y0: float) -> None:
        size, ln = fit_size("«" + s.get("quote", "") + "»", self.font, 28, 14, self.W - 2 * MX - 40, max(1, int((y0 - BOTTOM) // (28 * LEAD))) + 4)
        if size < 28:
            self.reductions.append(f"diapositiva {si + 1}: cita reducida de 28 a {size} pt")
        self._lines(ln, MX + 20, y0 - size, size, self.font, self.th["text"])

    def table(self, si: int, s: dict, y0: float) -> None:
        tb = s.get("table") or {}
        rows = ([list(map(str, tb["header"]))] if tb.get("header") else []) + [["" if v is None else str(v) for v in r] for r in tb.get("rows") or []]
        if not rows:
            return
        has_head = bool(tb.get("header"))
        ncol = max(len(r) for r in rows)
        rows = [r + [""] * (ncol - len(r)) for r in rows]
        colw = (self.W - 2 * MX) / ncol
        avail = y0 - BOTTOM
        size, smax = 14, 14

        def row_h(r, sz):
            return max(len(wrap(v, self.font, sz, colw - 8)) for v in r) * sz * LEAD + 8
        while size > 8 and sum(row_h(r, size) for r in rows) > avail:
            size -= 1
        if size < smax:
            self.reductions.append(f"diapositiva {si + 1}: tabla reducida de {smax} a {size} pt")
        y, first = y0, True
        for n, r in enumerate(rows):
            h = row_h(r, size)
            if y - h < BOTTOM and not first:
                y = self.page(si, s, cont=True)
                self.warnings.append(f"diapositiva {si + 1}: la tabla continúa en otra página (cabecera repetida)")
                if has_head and n:
                    y = self._row(rows[0], y, colw, size, row_h(rows[0], size), True)
            y = self._row(r, y, colw, size, h, has_head and n == 0)
            first = False

    def _row(self, r: list[str], y: float, colw: float, size: int, h: float, head: bool) -> float:
        c = self.c
        for j, v in enumerate(r):
            x = MX + j * colw
            if head:
                c.setFillColor(self.hex(self.th["primary"]))
                c.setFillAlpha(0.18)
                c.rect(x, y - h, colw, h, fill=1, stroke=0)
                c.setFillAlpha(1)
            c.setStrokeColor(self.hex(self.th["text"]))
            c.setLineWidth(0.4)
            c.rect(x, y - h, colw, h, fill=0, stroke=1)
            self._lines(wrap(v, self.bold if head else self.font, size, colw - 8), x + 4, y - 4 - size, size, self.bold if head else self.font, self.th["text"])
        return y - h

    def image(self, si: int, s: dict, y0: float) -> None:
        if not s.get("image") and not s.get("image_ref"):               # diapositiva de imagen aún vacía: no puede impedir exportar el resto
            self.warnings.append(f"diapositiva {si + 1}: sin imagen (se exporta solo el título)")
            return
        raw = _r.slide_image_bytes(s, self.assets)
        if raw is None:
            raise ExportError(f"la imagen de la diapositiva {si + 1} no se pudo leer (activo ausente, hash distinto o datos no válidos)")
        from reportlab.lib.utils import ImageReader
        try:
            ir = ImageReader(io.BytesIO(raw))
            iw, ih = ir.getSize()
        except Exception as exc:                                                    # noqa: BLE001
            raise ExportError(f"la imagen de la diapositiva {si + 1} no es una imagen válida: {type(exc).__name__}") from exc
        bw, bh = self.W - 2 * MX, y0 - BOTTOM
        sc = min(bw / iw, bh / ih)
        self.c.drawImage(ir, MX + (bw - iw * sc) / 2, BOTTOM + (bh - ih * sc) / 2, iw * sc, ih * sc, mask="auto")

    # ── gráfico (chartspec del backend: barras, líneas, circular) ──
    def chart(self, si: int, s: dict, y0: float) -> None:
        from reportlab.graphics import renderPDF
        from reportlab.graphics.charts.barcharts import VerticalBarChart
        from reportlab.graphics.charts.linecharts import HorizontalLineChart
        from reportlab.graphics.charts.piecharts import Pie
        from reportlab.graphics.shapes import Drawing, Rect, String
        ch = s.get("chart") or {}
        cats = [str(x) for x in ch.get("categories") or []]
        series = [(str(x.get("name", "")), list(x.get("values") or [])) for x in ch.get("series") or []]
        bw, bh = self.W - 2 * MX, y0 - BOTTOM
        cats, series = [_r.solo_dibujable(x) for x in cats], [(_r.solo_dibujable(x), v) for x, v in series]
        fuente = _r.pdf_fuente_unica(" ".join(cats + [x for x, _ in series]), self.font)
        if not cats or not series:
            self.warnings.append(f"diapositiva {si + 1}: gráfico sin datos (no hay nada que dibujar)")
            self._lines(["(gráfico sin datos)"], MX, y0 - 18, 16, self.font, self.th["text"])
            return
        n = max(len(cats), *(len(v) for _, v in series))
        if len(cats) < n or any(len(v) < n for _, v in series):
            self.warnings.append(f"diapositiva {si + 1}: el gráfico tenía series y categorías de distinta longitud: se completaron con vacío/0")
        cats = cats + [""] * (n - len(cats))
        data = [[float(x) for x in v] + [0.0] * (n - len(v)) for _, v in series]
        kind = ch.get("kind", "bar")
        d = Drawing(bw, bh)
        col = lambda i: self.hex(PALETTE[i % len(PALETTE)])                          # noqa: E731
        fs = max(7, min(12, int(bw / max(1, n) / 6)))
        leg_h = 22
        if kind == "pie":
            if len(series) > 1:
                self.warnings.append(f"diapositiva {si + 1}: gráfico circular de varias series: solo se dibuja la primera")
            pie = Pie()
            side = min(bw * 0.45, bh - 60)
            pie.x, pie.y, pie.width, pie.height = bw / 2 - side / 2, 30, side, side
            pie.data = [abs(x) or 0.0001 for x in data[0]]
            pie.labels = [f"{c}" for c in cats]
            pie.sideLabels = 1
            pie.slices.fontName, pie.slices.fontSize = fuente, fs
            for i in range(n):
                pie.slices[i].fillColor = col(i)
            d.add(pie)
        else:
            g = VerticalBarChart() if kind in ("bar", "waterfall") else HorizontalLineChart()
            g.x, g.y, g.width, g.height = 50, 40 + leg_h, bw - 80, bh - 60 - leg_h
            g.data = data
            g.categoryAxis.categoryNames = cats
            g.categoryAxis.labels.fontName = g.valueAxis.labels.fontName = fuente
            g.categoryAxis.labels.fontSize = g.valueAxis.labels.fontSize = fs
            g.categoryAxis.labels.boxAnchor = "n"
            g.categoryAxis.labels.dy = -4
            for i in range(len(data)):
                if kind != "line":
                    g.bars[i].fillColor = col(i)
                else:
                    g.lines[i].strokeColor, g.lines[i].strokeWidth = col(i), 2
            if kind != "line":
                g.barLabelFormat = "%s"
                g.barLabels.fontName, g.barLabels.fontSize, g.barLabels.nudge = self.font, max(6, fs - 2), 6
            d.add(g)
        if leg_h:
            x = 50
            for i, (name, _v) in enumerate(series if kind != "pie" else series[:1]):
                d.add(Rect(x, 10, 10, 10, fillColor=col(i), strokeColor=None))
                d.add(String(x + 14, 11, name, fontName=fuente, fontSize=11, fillColor=self.hex(self.th["text"])))
                x += 30 + _r.pdf_width(name, self.font, 11)
        renderPDF.draw(d, self.c, MX, BOTTOM)

    def finish(self) -> bytes:
        self.c.showPage()
        self.c.save()
        return self.buf.getvalue()


def render(spec: dict, assets_dir: Path | None = None) -> tuple[bytes, dict]:
    """PDF de la presentación + informe {pages, warnings, reductions, declared}. Verificado por texto extraído (ExportError si falta algo)."""
    dk = _Deck(spec, assets_dir)
    for si, s in enumerate(spec["slides"]):
        lay = s["layout"]
        y = dk.page(si, s)
        if lay in ("title", "section"):
            if s.get("subtitle"):
                size, ln = fit_size(s["subtitle"], dk.font, 22, 12, dk.W - 2 * MX, 6)
                dk._lines(ln, MX, y - size, size, dk.font, dk.th["text"])
        elif lay == "bullets":
            dk.bullet_list(si, s, [str(b) for b in s.get("bullets") or []], MX + 20, dk.W - 2 * MX - 20, y, 22)
        elif lay == "two_columns":
            dk.two_columns(si, s, y)
        elif lay == "quote":
            dk.quote(si, s, y)
        elif lay == "table":
            dk.table(si, s, y)
        elif lay == "chart":
            dk.chart(si, s, y)
        elif lay == "image":
            dk.image(si, s, y)
    data = dk.finish()
    declared = []
    if any(s.get("notes") for s in spec["slides"]):
        declared.append("notas del orador no incluidas en el PDF")
    rep = {"pages": len(dk.pages), "warnings": dk.warnings, "reductions": dk.reductions, "declared": declared, "slide_pages": dk.pages}
    _verify(spec, data, dk, rep)
    return data, rep


def _verify(spec: dict, data: bytes, dk: _Deck, rep: dict) -> None:
    """Reabre el PDF y comprueba, página a página, que el texto de cada diapositiva está (salvo CJK: fuente CID no extraíble, declarado)."""
    from pypdf import PdfReader
    try:
        pages = PdfReader(io.BytesIO(data)).pages
    except Exception as exc:                                                        # noqa: BLE001
        raise ExportError(f"el PDF generado no se pudo reabrir: {type(exc).__name__}") from exc
    if len(pages) != len(dk.pages):
        raise ExportError(f"el PDF tiene {len(pages)} páginas y se dibujaron {len(dk.pages)}")
    if dk.cjk:
        rep["declared"].append("texto chino/japonés/coreano: fuente CID sin extracción de texto, ese contenido no se verifica por texto")
    por_slide: dict[int, str] = {}
    for pi, si in enumerate(dk.pages):
        por_slide[si] = por_slide.get(si, "") + (pages[pi].extract_text() or "")
    faltan = []
    for si, s in enumerate(spec["slides"]):
        for t in export_map.slide_texts(s):
            if _r._CJK_RUN.search(t):                                               # fuente CID: pypdf no recupera su texto
                continue
            if export_map.norm(_r.solo_dibujable(t)) not in export_map.norm(por_slide.get(si, "")):
                faltan.append(f"diapositiva {si + 1}: {t[:40]!r}")
    if faltan:
        raise ExportError("el PDF perdió texto: " + "; ".join(faltan[:4]) + (f" (+{len(faltan) - 4} más)" if len(faltan) > 4 else ""))
