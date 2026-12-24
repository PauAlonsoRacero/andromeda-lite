"""office_chart.py — gráficos nativos de Office (editables, con su libro de Excel dentro) para PPTX y DOCX.

python-pptx escribe el XML del gráfico y XlsxWriter el libro incrustado; aquí se pintan con el estilo y se cuelgan de un documento Word, que
python-docx no sabe hacer. `problems` comprueba que lo que se ve (caché del gráfico) y lo que se edita (el libro) dicen lo mismo."""
from __future__ import annotations

import io
import re

from lxml import etree

from app.environments import chart_forge
from app.environments.design_system import Style, office_font

C = "http://schemas.openxmlformats.org/drawingml/2006/chart"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS = {"c": C, "a": A, "r": R}
CT_CHART = "application/vnd.openxmlformats-officedocument.drawingml.chart+xml"
CT_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def data(chart: dict):
    from pptx.chart.data import CategoryChartData
    d = CategoryChartData()
    chart = _apilada(chart) or chart
    d.categories = [str(c) for c in chart.get("categories") or []]
    for s in chart.get("series") or []:
        d.add_series(str(s["name"]), [float(v) for v in s["values"]])
    return d


def _apilada(chart: dict) -> dict | None:
    """La cascada, como columnas apiladas con la base transparente: editable en Office, sin complementos."""
    if chart.get("kind") != "waterfall" or not chart.get("series"):
        return None
    return chart_forge.stacked(chart.get("categories") or [], chart["series"][0]["values"], str(chart["series"][0].get("name") or ""))


def kind(chart: dict):
    from pptx.enum.chart import XL_CHART_TYPE
    if chart.get("kind") == "waterfall":
        return XL_CHART_TYPE.COLUMN_STACKED if _apilada(chart) else XL_CHART_TYPE.COLUMN_CLUSTERED
    return {"bar": XL_CHART_TYPE.COLUMN_CLUSTERED, "line": XL_CHART_TYPE.LINE_MARKERS, "pie": XL_CHART_TYPE.DOUGHNUT}[chart.get("kind", "bar")]


def paint(chart, st: Style, pt: float, *, themed: bool) -> None:
    """Colores, fuente y rejilla del estilo sobre un `pptx.chart.chart.Chart`. Con `themed` los colores son los del tema del archivo
    (accent1…6): cambiar el tema en Office cambia el gráfico."""
    from pptx.dml.color import RGBColor
    from pptx.enum.chart import XL_LEGEND_POSITION, XL_TICK_LABEL_POSITION, XL_TICK_MARK
    from pptx.enum.dml import MSO_THEME_COLOR
    from pptx.util import Pt
    acc = [MSO_THEME_COLOR.ACCENT_1, MSO_THEME_COLOR.ACCENT_2, MSO_THEME_COLOR.ACCENT_3, MSO_THEME_COLOR.ACCENT_4, MSO_THEME_COLOR.ACCENT_5, MSO_THEME_COLOR.ACCENT_6]
    col = st.charts()
    rgb = lambda h: RGBColor.from_string(h[1:].upper())                       # noqa: E731

    def color(fmt, i):
        fmt.solid()
        if themed:
            fmt.fore_color.theme_color = acc[i % 6]
        else:
            fmt.fore_color.rgb = rgb(col[i % 6])
    marco = etree.Element(f"{{{C}}}spPr")                                       # sin recuadro ni fondo: manda el de la página
    etree.SubElement(marco, f"{{{A}}}noFill")
    etree.SubElement(etree.SubElement(marco, f"{{{A}}}ln"), f"{{{A}}}noFill")
    chart._chartSpace.find(f"{{{C}}}chart").addnext(marco)                      # noqa: SLF001
    chart.font.size, chart.font.name = Pt(pt), office_font(st, "body")
    chart.font.color.rgb = rgb(st.colors["text"])
    plot, series = chart.plots[0], list(chart.plots[0].series)
    tipo = etree.QName(plot._element).localname                               # noqa: SLF001
    chart.has_title = False
    if tipo == "barChart" and (ag := plot._element.find(f"{{{C}}}grouping")) is not None and ag.get("val") == "stacked":      # noqa: SLF001 — cascada
        _pinta_cascada(chart, plot, series, st, color, rgb)
        return
    chart.has_legend = len(series) > 1 or not re.fullmatch(r"(?:Serie|Series)?\s*\d*", series[0].name.strip()) or tipo == "doughnutChart"
    if chart.has_legend:
        chart.legend.position = XL_LEGEND_POSITION.RIGHT if tipo == "doughnutChart" else XL_LEGEND_POSITION.TOP
        chart.legend.include_in_layout = False
    if tipo == "doughnutChart":
        n = len(list(plot.categories))
        for i in range(n):
            color(series[0].points[i].format.fill, i)
        plot.has_data_labels = True
        plot.data_labels.show_percentage, plot.data_labels.show_value = True, False
        plot.data_labels.font.color.rgb = rgb(st.colors["background"])
        return
    for i, s in enumerate(series):
        if tipo == "lineChart":
            color(s.format.line.fill, i)
            s.format.line.width = Pt(2.25)
            s.smooth = False
            color(s.marker.format.fill, i)
            s.marker.format.line.fill.background()
        else:
            color(s.format.fill, i)
            s.invert_if_negative = False
    if tipo == "barChart":
        plot.gap_width = 60
        if len(series) == 1 and len(list(plot.categories)) <= 10:
            plot.has_data_labels = True
            plot.data_labels.show_value = True
    ca, va = chart.category_axis, chart.value_axis
    ca.tick_label_position = XL_TICK_LABEL_POSITION.LOW                        # con negativos las categorías quedaban encima de las barras
    ca.major_tick_mark = va.major_tick_mark = XL_TICK_MARK.NONE
    ca.format.line.color.rgb = rgb(st.colors["border"])
    va.format.line.fill.background()
    va.has_major_gridlines = True
    va.major_gridlines.format.line.color.rgb = rgb(st.colors["border"])


def _pinta_cascada(chart, plot, series, st: Style, color, rgb) -> None:
    from pptx.enum.chart import XL_TICK_MARK
    chart.has_legend = False
    plot.gap_width, plot.overlap = 50, 100
    series[0].format.fill.background()
    color(series[1].format.fill, 0)
    for s, tono in ((series[2], "positive"), (series[3], "negative")):
        s.format.fill.solid()
        s.format.fill.fore_color.rgb = rgb(st.colors[tono])
    for s in series[1:]:
        s.invert_if_negative = False
        s.data_labels.show_value, s.data_labels.number_format, s.data_labels.number_format_is_linked = True, {"+": "+#,##0.##;;", "−": "-#,##0.##;;"}.get(s.name, "#,##0.##;;"), False
        s.data_labels.font.color.rgb = rgb(st.colors["background"])
    ca, va = chart.category_axis, chart.value_axis
    ca.major_tick_mark = va.major_tick_mark = XL_TICK_MARK.NONE
    ca.format.line.color.rgb = rgb(st.colors["border"])
    va.format.line.fill.background()
    va.has_major_gridlines = True
    va.major_gridlines.format.line.color.rgb = rgb(st.colors["border"])


def add_to_docx(doc, chart: dict, st: Style, *, width: int, height: int, alt: str = "", par=None):
    """Gráfico nativo en un documento python-docx, con el libro en `word/embeddings/`. Devuelve el párrafo."""
    from docx.opc.constants import RELATIONSHIP_TYPE as RT
    from docx.opc.packuri import PackURI
    from docx.opc.part import Part
    from pptx.chart.chart import Chart
    from pptx.oxml import parse_xml
    d, tipo = data(chart), kind(chart)
    raiz = parse_xml(d.xml_bytes(tipo))
    paint(Chart(raiz, None), st, 9, themed=False)
    pkg = doc.part.package
    usados = {str(p.partname) for p in pkg.iter_parts()}
    n = next(i for i in range(1, 9999) if f"/word/charts/chart{i}.xml" not in usados)
    libro = Part(PackURI(f"/word/embeddings/Microsoft_Excel_Sheet{n}.xlsx"), CT_XLSX, _workbook(d), pkg)
    parte = Part(PackURI(f"/word/charts/chart{n}.xml"), CT_CHART, b"", pkg)
    ext = etree.SubElement(raiz, f"{{{C}}}externalData")
    ext.set(f"{{{R}}}id", parte.relate_to(libro, RT.PACKAGE))
    etree.SubElement(ext, f"{{{C}}}autoUpdate", val="0")
    for tras in raiz.findall(f"{{{C}}}printSettings") + raiz.findall(f"{{{C}}}userShapes"):
        raiz.append(tras)
    parte._blob = etree.tostring(raiz, xml_declaration=True, encoding="UTF-8", standalone=True)     # noqa: SLF001 — Part guarda sus bytes ahí
    rid = doc.part.relate_to(parte, RT.CHART)
    par = par or doc.add_paragraph()
    ids = [int(v) for v in doc.element.xpath("//wp:docPr/@id") if v.isdigit()]
    from xml.sax.saxutils import quoteattr

    from docx.oxml import parse_xml as docx_xml
    par.add_run()._r.append(docx_xml(                                                                 # noqa: SLF001
        '<w:drawing xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><wp:inline xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" distT="0" distB="0" distL="0" distR="0">'
        f'<wp:extent cx="{int(width)}" cy="{int(height)}"/><wp:docPr id="{max(ids, default=0) + 1}" name="Grafico {n}" descr={quoteattr(alt[:300])}/><wp:cNvGraphicFramePr/>'
        f'<a:graphic xmlns:a="{A}"><a:graphicData uri="{C}"><c:chart xmlns:c="{C}" xmlns:r="{R}" r:id="{rid}"/></a:graphicData></a:graphic></wp:inline></w:drawing>'))
    return par


def _workbook(d) -> bytes:
    from pptx.chart.xlsx import CategoryWorkbookWriter
    return CategoryWorkbookWriter(d).xlsx_blob


# ── comprobar y sincronizar ──
def cache(xml: bytes) -> dict:
    """Lo que el gráfico DIBUJA: {kind, categories, series} leído de su XML."""
    r = etree.fromstring(xml, etree.XMLParser(resolve_entities=False, no_network=True))
    plot = next(e for e in r.find(".//c:plotArea", NS) if etree.QName(e).localname.endswith("Chart"))
    pts = lambda e: [p.text for p in e.findall(".//c:pt/c:v", NS)] if e is not None else []      # noqa: E731
    ser = plot.findall("c:ser", NS)
    return {"kind": {"barChart": "bar", "lineChart": "line", "pieChart": "pie", "doughnutChart": "pie"}.get(etree.QName(plot).localname, "other"),
            "categories": pts(ser[0].find("c:cat", NS)) if ser else [], "series": [{"name": (pts(s.find("c:tx", NS)) or [""])[0], "values": [float(v) for v in pts(s.find("c:val", NS))]} for s in ser]}


def book(xlsx: bytes) -> dict:
    """Lo que el gráfico EDITA: la primera hoja del libro incrustado."""
    from openpyxl import load_workbook
    ws = load_workbook(io.BytesIO(xlsx), data_only=True).worksheets[0]
    f = [list(r) for r in ws.iter_rows(values_only=True)]
    head = f[0] if f else []
    return {"categories": [str(r[0]) for r in f[1:]], "series": [{"name": str(h), "values": [float(r[j]) for r in f[1:] if r[j] is not None]} for j, h in enumerate(head) if j and h is not None]}


def problems(chart_xml: bytes, xlsx: bytes) -> list[str]:
    a, b = cache(chart_xml), book(xlsx)
    out = []
    if a["categories"] != b["categories"]:
        out.append("las categorías del gráfico y del libro incrustado no coinciden")
    if [s["name"] for s in a["series"]] != [s["name"] for s in b["series"]]:
        out.append("las series del gráfico y del libro incrustado no coinciden")
    elif any(len(x["values"]) != len(y["values"]) or any(abs(p - q) > 1e-9 * max(1, abs(p)) for p, q in zip(x["values"], y["values"], strict=True)) for x, y in zip(a["series"], b["series"], strict=True)):
        out.append("los valores del gráfico y del libro incrustado no coinciden")
    return out


def update(chart_xml: bytes, chart: dict) -> tuple[bytes, bytes]:
    """(XML, libro) con datos nuevos y el mismo formato: se cambian los dos a la vez, nunca solo lo que se ve."""
    from pptx.chart.chart import Chart
    from pptx.oxml import parse_xml
    raiz, d = parse_xml(chart_xml), data(chart)
    from pptx.chart.xmlwriter import SeriesXmlRewriterFactory
    SeriesXmlRewriterFactory(Chart(raiz, None).chart_type, d).replace_series_data(raiz)
    return etree.tostring(raiz, xml_declaration=True, encoding="UTF-8", standalone=True), _workbook(d)


CHART_PART = re.compile(r"^(word|ppt|xl)/charts/chart\d+\.xml$")
