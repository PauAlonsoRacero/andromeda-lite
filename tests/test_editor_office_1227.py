"""1.2 · editar, meter, quitar y deshacer sobre archivos de Office de verdad, sin perder su formato."""
from __future__ import annotations

import io
import zipfile

import pytest

from app.artifacts import artifact_snapshots as SN
from app.environments import surgical_editor as SE
from app.environments import xlsx_patch as X
from app.environments import xlsx_rows


# ── archivos de partida ──
def word() -> bytes:
    from docx import Document
    from docx.shared import RGBColor
    d = Document()
    d.add_heading("Informe anual", 0)
    d.add_heading("Resumen", 1)
    p = d.add_paragraph("Las ventas suben un ")
    r = p.add_run("12 %")
    r.bold, r.font.color.rgb = True, RGBColor(0xC0, 0, 0)
    p.add_run(" respecto a 2024.")
    d.add_heading("Detalle", 2)
    d.add_paragraph("Texto del detalle.")
    d.add_heading("Riesgos", 1)
    d.add_paragraph("Un riesgo", style="List Bullet")
    t = d.add_table(3, 2, style="Table Grid")
    for i, f in enumerate([("Mes", "Ventas"), ("Enero", "10"), ("Febrero", "12")]):
        for j, v in enumerate(f):
            t.cell(i, j).text = v
    d.sections[0].footer.paragraphs[0].text = "Acme 2024"
    b = io.BytesIO()
    d.save(b)
    return b.getvalue()


def ppt() -> bytes:
    from pptx import Presentation
    from pptx.chart.data import CategoryChartData
    from pptx.enum.chart import XL_CHART_TYPE
    from pptx.util import Inches, Pt
    p = Presentation()
    a = p.slides.add_slide(p.slide_layouts[0])
    a.shapes.title.text = "Plan 2025"
    b = p.slides.add_slide(p.slide_layouts[1])
    b.shapes.title.text = "Objetivos"
    tf = b.placeholders[1].text_frame
    tf.text = "Crecer"
    tf.paragraphs[0].runs[0].font.size = Pt(31)
    tf.add_paragraph().text = "Contratar"
    c = p.slides.add_slide(p.slide_layouts[5])
    c.shapes.title.text = "Datos"
    cd = CategoryChartData()
    cd.categories = ["A", "B"]
    cd.add_series("S", (1, 2))
    c.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, 0, Inches(2), Inches(4), Inches(3), cd)
    t = c.shapes.add_table(2, 2, Inches(5), Inches(2), Inches(4), Inches(1)).table
    for i in range(2):
        for j in range(2):
            t.cell(i, j).text = f"{i}{j}"
    s = io.BytesIO()
    p.save(s)
    return s.getvalue()


def excel() -> bytes:
    from openpyxl import Workbook
    from openpyxl.chart import BarChart, Reference
    from openpyxl.formatting.rule import CellIsRule
    from openpyxl.styles import Font, PatternFill
    from openpyxl.workbook.defined_name import DefinedName
    wb = Workbook()
    ws = wb.active
    ws.title = "Datos"
    for f in [("Mes", "Ventas"), ("Enero", 10), ("Febrero", 12), ("Marzo", 14), ("Total", "=SUM(B2:B4)")]:
        ws.append(f)
    ws["B2"].font = Font(bold=True)
    ws.conditional_formatting.add("B2:B4", CellIsRule(operator="greaterThan", formula=["11"], fill=PatternFill("solid", bgColor="00FF00")))
    ws.merge_cells("A7:B7")
    ch = BarChart()
    ch.add_data(Reference(ws, min_col=2, min_row=1, max_row=4), titles_from_data=True)
    ws.add_chart(ch, "D2")
    r = wb.create_sheet("Resumen")
    r["A1"], r["A2"], r["A3"] = "=Datos!B5", "=Datos!B3*2", "=SUM(Datos!B2:B4)"
    wb.defined_names["Feb"] = DefinedName("Feb", attr_text="Datos!$B$3")
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def textos(d, k):
    return [p.get("text", "") for p in SE.outline(d, k)]


# ── Word ──
def test_word_cambia_una_cifra_y_su_negrita_roja_se_queda():
    from docx import Document
    d, hecho = SE.apply(word(), "docx", [{"op": "replace", "target": "p3", "text": "Las ventas suben un 15 % respecto a 2024."}])
    p = Document(io.BytesIO(d)).paragraphs[2]
    r = next(r for r in p.runs if "15" in r.text)
    assert p.text == "Las ventas suben un 15 % respecto a 2024." and r.bold and str(r.font.color.rgb) == "C00000" and hecho


def test_word_borra_el_titulo_por_su_texto_y_un_apartado_entero():
    d, _ = SE.apply(word(), "docx", [{"op": "delete", "target": "Informe anual"}])
    assert "Informe anual" not in textos(d, "docx") and "Resumen" in textos(d, "docx")
    d, _ = SE.apply(word(), "docx", [{"op": "delete", "target": "Resumen", "section": True}])
    ts = textos(d, "docx")
    assert "Detalle" not in ts and "Texto del detalle." not in ts and "Riesgos" in ts and "Informe anual" in ts


def test_word_mete_titulos_parrafos_y_filas_con_el_estilo_de_los_que_hay():
    from docx import Document
    d, _ = SE.apply(word(), "docx", [
        {"op": "insert_before", "target": "Riesgos", "style": "heading1", "text": "Plan"}, {"op": "insert_after", "target": "Un riesgo", "text": "Otro riesgo\nY otro"},
        {"op": "insert_after", "target": "t1.r1", "cells": ["Diciembre", "9"]}, {"op": "find_replace", "find": "2024", "text": "2025"}, {"op": "move", "target": "Texto del detalle.", "to": "Informe anual"}])
    doc = Document(io.BytesIO(d))
    est = {p.text: p.style.name for p in doc.paragraphs}
    assert est["Plan"] == "Heading 1" and est["Y otro"] == "List Bullet"
    assert [c.text for c in doc.tables[0].rows[1].cells] == ["Diciembre", "9"] and len(doc.tables[0].rows) == 4
    assert doc.sections[0].footer.paragraphs[0].text == "Acme 2025" and doc.paragraphs[1].text == "Texto del detalle."


def test_word_una_tabla_nueva_y_un_texto_ambiguo():
    d, _ = SE.apply(word(), "docx", [{"op": "insert_after", "target": "p7", "rows": [["a", "b"], [1, 2]]}])
    assert sum(p["kind"] == "table" for p in SE.outline(d, "docx")) == 2
    with pytest.raises(SE.EditError, match="varias piezas"):
        SE.apply(word(), "docx", [{"op": "delete", "target": "riesgo"}])
    with pytest.raises(SE.EditError, match="no hay ninguna pieza"):
        SE.apply(word(), "docx", [{"op": "delete", "target": "Inexistente"}])


def test_word_no_pierde_el_salto_de_seccion_ni_deja_una_celda_sin_parrafo():
    from docx import Document
    from docx.enum.section import WD_SECTION
    d = Document()
    d.add_paragraph("uno")
    d.add_section(WD_SECTION.NEW_PAGE)
    d.add_paragraph("dos")
    d.add_table(1, 1).cell(0, 0).text = "x"
    b = io.BytesIO()
    d.save(b)
    salto = next(p["id"] for p in _docx_todo(b.getvalue()) if p["_e"].find(f"{SE.W}pPr/{SE.W}sectPr") is not None)
    out, _ = SE.apply(b.getvalue(), "docx", [{"op": "delete", "target": salto}, {"op": "delete", "target": "t1.r1.c1"}])
    r = Document(io.BytesIO(out))
    assert len(r.sections) == 2 and r.tables[0].cell(0, 0).text == "" and r.tables[0].cell(0, 0).paragraphs


def _docx_todo(d):
    return [p for p in SE._Docx(d).piezas if p["kind"] != "table"]


# ── PowerPoint ──
def test_ppt_cambia_textos_en_su_sitio_y_conserva_el_tamano():
    from pptx import Presentation
    d, _ = SE.apply(ppt(), "pptx", [{"op": "replace", "target": "Crecer", "text": "Crecer un 20 %"}, {"op": "replace", "target": "s1", "text": "Plan 2026"},
                                    {"op": "insert_after", "target": "Contratar", "text": "Formar"}, {"op": "replace", "target": "s3.4.r2", "cells": ["x", "y"]}])
    p = Presentation(io.BytesIO(d))
    tf = p.slides[1].placeholders[1].text_frame
    assert [q.text for q in tf.paragraphs] == ["Crecer un 20 %", "Contratar", "Formar"] and tf.paragraphs[0].runs[0].font.size.pt == 31
    assert p.slides[0].shapes.title.text == "Plan 2026" and "x | y" in textos(d, "pptx")


def test_ppt_mete_con_el_patron_reordena_y_quita():
    from pptx import Presentation
    d, _ = SE.apply(ppt(), "pptx", [{"op": "insert_after", "target": "s2", "title": "Riesgos", "bullets": ["Uno", "Dos"], "notes": "Hablar despacio"}, {"op": "delete", "target": "s1"}, {"op": "move", "target": "s3", "to": 1}])
    p = Presentation(io.BytesIO(d))
    assert [s.shapes.title.text for s in p.slides] == ["Datos", "Objetivos", "Riesgos"]
    n = p.slides[2]
    assert n.slide_layout.name == p.slides[1].slide_layout.name and n.placeholders[1].text_frame.text == "Uno\nDos" and "despacio" in n.notes_slide.notes_text_frame.text
    with zipfile.ZipFile(io.BytesIO(d)) as z:
        assert len([n for n in z.namelist() if n.startswith("ppt/slides/slide")]) == 3                      # la quitada no se queda escondida dentro


def test_ppt_cambia_los_datos_del_grafico_y_borra_un_titulo():
    from pptx import Presentation
    i = next(p["id"] for p in SE.outline(ppt(), "pptx") if p["kind"] == "chart")
    d, _ = SE.apply(ppt(), "pptx", [{"op": "set_chart", "target": i, "chart": {"categories": ["X", "Y", "Z"], "series": [{"name": "N", "values": [3, 4, 5]}]}}, {"op": "delete", "target": "Datos"}])
    ch = next(s for s in Presentation(io.BytesIO(d)).slides[2].shapes if s.has_chart).chart
    assert list(ch.plots[0].series[0].values) == [3, 4, 5] and "Datos" not in textos(d, "pptx")
    with pytest.raises(SE.EditError):
        SE.apply(ppt(), "pptx", [{"op": "set_chart", "target": i, "chart": {"categories": ["X"], "series": [{"name": "N", "values": [3, 4]}]}}])


def test_ppt_dibujado_con_cajas_sueltas_como_los_de_los_entornos():
    from app.artifacts import kinds
    from app.artifacts.store import ArtifactStore
    import tempfile
    st = ArtifactStore(tempfile.mkdtemp())
    a = st.create("slides", "T", {"title": "T", "slides": [{"layout": "title", "title": "Portada"}, {"layout": "bullets", "title": "Lo que hay", "bullets": ["Uno", "Dos"]}]})
    data = kinds.get("slides").export(a, "pptx", st.folder(a["id"]))[0]
    d, _ = SE.apply(data, "pptx", [{"op": "insert_after", "target": "s2", "title": "Lo que viene", "bullets": ["Tres", "Cuatro"]}])
    ts = textos(d, "pptx")
    assert "Lo que viene" in ts and any("Tres" in t for t in ts) and len([p for p in SE.outline(d, "pptx") if p["kind"] == "slide"]) == 3


# ── Excel ──
def libro(d):
    from openpyxl import load_workbook
    return load_workbook(io.BytesIO(d))


def test_excel_celdas_rangos_y_formulas_que_se_arrastran():
    d, _ = SE.apply(excel(), "xlsx", [{"op": "replace", "target": "Datos!B2", "value": 20}, {"op": "replace", "target": "Datos!C2:C4", "value": "=B2*2"}, {"op": "replace", "target": "Datos!A2", "text": "1.234,50"},
                                      {"op": "delete", "target": "Datos!A3"}, {"op": "find_replace", "find": "Marzo", "text": "Abril"}])
    ws = libro(d)["Datos"]
    assert ws["B2"].value == 20 and ws["B2"].font.bold and ws["C4"].value == "=B4*2" and ws["A2"].value == 1234.5 and ws["A3"].value is None and ws["A4"].value == "Abril"


def test_excel_meter_filas_mueve_todo_lo_que_apunta_alli():
    d, _ = SE.apply(excel(), "xlsx", [{"op": "insert_before", "target": "Datos!3", "rows": [["Extra", 100], ["Otra", 50]]}])
    wb = libro(d)
    ws, r = wb["Datos"], wb["Resumen"]
    assert ws["A3"].value == "Extra" and ws["B7"].value == "=SUM(B2:B6)" and r["A1"].value == "=Datos!B7" and r["A2"].value == "=Datos!B5*2"
    assert wb.defined_names["Feb"].attr_text == "Datos!$B$5" and [str(m) for m in ws.merged_cells.ranges] == ["A9:B9"]
    assert [str(k.sqref) for k in ws.conditional_formatting] == ["B2:B6"] and ws._charts[0].series[0].val.numRef.f.replace("'", "") == "Datos!$B$2:$B$6"
    assert X.problems(d) == []


def test_excel_una_fila_nueva_pegada_al_total_entra_en_la_suma():
    d, _ = SE.apply(excel(), "xlsx", [{"op": "insert_before", "target": "Datos!5", "cells": ["Abril", 9]}])
    assert libro(d)["Datos"]["B6"].value == "=SUM(B2:B5)"
    d, _ = SE.apply(excel(), "xlsx", [{"op": "insert_after", "target": "Datos!4", "cells": ["Abril", 9]}])
    assert libro(d)["Datos"]["B6"].value == "=SUM(B2:B5)"


def test_excel_quitar_filas_y_columnas_nunca_deja_un_ref():
    with pytest.raises(SE.EditError, match="Resumen"):
        SE.apply(excel(), "xlsx", [{"op": "delete", "target": "Datos!3"}])                # la usan Resumen!A2 y un nombre
    d, _ = SE.apply(excel(), "xlsx", [{"op": "delete", "target": "Datos!4"}])
    wb = libro(d)
    assert wb["Datos"]["B4"].value == "=SUM(B2:B3)" and wb["Resumen"]["A3"].value == "=SUM(Datos!B2:B3)" and X.problems(d) == []
    d, _ = SE.apply(excel(), "xlsx", [{"op": "insert_before", "target": "Datos!A"}])
    wb = libro(d)
    assert wb["Datos"]["C5"].value == "=SUM(C2:C4)" and wb["Resumen"]["A1"].value == "=Datos!C5" and X.problems(d) == []


@pytest.mark.parametrize("f, sale", [("SUM(B2:B4)", "SUM(B2:B5)"), ("$B$3+B2", "$B$4+B2"), ('IF(A3="B3",1,B9)', 'IF(A4="B3",1,B10)'), ("Otra!B3", "Otra!B3"), ("'Mi hoja'!B3", "'Mi hoja'!B4"), ("SUM(B:B)", "SUM(B:B)"), ("SUM(3:3)", "SUM(4:4)"), ("LOG10(5)", "LOG10(5)")])
def test_mover_una_formula(f, sale):
    assert xlsx_rows.shift_formula(f, "Mi hoja", True, "row", 3, 1) == sale


def test_lo_que_no_se_puede_se_dice_y_no_toca_nada():
    for ops in ([], [{"op": "volar"}], [{"op": "replace", "target": "Nada!A1", "value": 1}], [{"op": "replace", "target": "Datos!A1:B1", "rows": [[1, 2, 3]]}]):
        with pytest.raises(SE.EditError):
            SE.apply(excel(), "xlsx", ops)
    with pytest.raises(SE.EditError):
        SE.kind_of("a.pdf")
    with pytest.raises((SE.EditError, X.PatchError)):
        SE.outline(b"no es un zip", "docx")


# ── herramienta, versiones y deshacer ──
@pytest.fixture
def ctx(tmp_path):
    from app.core.workspace import Workspace
    from app.data.version_store import VersionStore
    from app.execution.tools import ToolContext
    root = tmp_path / "ws"
    root.mkdir()
    return ToolContext(workspace=Workspace(root, versions=VersionStore(root, tmp_path / "vs")))


@pytest.mark.parametrize("ext, crea, ops, queda", [
    ("docx", word, [{"op": "delete", "target": "Informe anual"}], "Resumen"),
    ("pptx", ppt, [{"op": "delete", "target": "s1"}], "Objetivos"),
    ("xlsx", excel, [{"op": "replace", "target": "Datos!A2", "text": "Lunes"}], "Lunes")])
def test_editar_deshacer_y_rehacer_un_archivo_del_proyecto(ctx, ext, crea, ops, queda):
    from app.artifacts.office_edit import _handler
    ruta, ws = f"a.{ext}", ctx.workspace
    ws.write_bytes(ruta, crea())
    p = ws.root / ruta
    v1 = p.read_bytes()
    assert queda not in str(textos(v1, ext)) or ext != "xlsx"
    assert "Piezas de" in _handler(ctx, {"path": ruta})
    assert "undo" in _handler(ctx, {"path": ruta, "action": "apply", "ops": ops})
    v2 = p.read_bytes()
    assert v2 != v1 and queda in str(textos(v2, ext)) and ctx.extra["outputs"][-1]["path"] == ruta
    assert [v["v"] for v in SN.versions(ws.versions, ruta)] == [1, 2] and SN.changes(ws.versions, ruta)
    _handler(ctx, {"path": ruta, "action": "undo"})
    assert p.read_bytes() == v1
    _handler(ctx, {"path": ruta, "action": "redo"})
    assert p.read_bytes() == v2


def test_deshacer_dos_veces_retrocede_dos_versiones_y_no_pisa_lo_de_fuera(ctx):
    from app.artifacts.office_edit import _handler
    from app.execution.tools import ToolError
    ws = ctx.workspace
    ws.write_bytes("a.docx", word())
    v1 = (ws.root / "a.docx").read_bytes()
    for t in ("Uno", "Dos"):
        _handler(ctx, {"path": "a.docx", "ops": [{"op": "insert_after", "target": "Riesgos", "text": t}]})
    _handler(ctx, {"path": "a.docx", "action": "undo"})
    _handler(ctx, {"path": "a.docx", "action": "undo"})
    assert (ws.root / "a.docx").read_bytes() == v1
    with pytest.raises(ToolError, match="nada que deshacer"):
        _handler(ctx, {"path": "a.docx", "action": "undo"})
    _handler(ctx, {"path": "a.docx", "action": "redo"})
    (ws.root / "a.docx").write_bytes(ppt())
    with pytest.raises(ToolError, match="fuera de Andromeda"):
        _handler(ctx, {"path": "a.docx", "action": "undo"})


def test_los_resultados_de_las_formulas_quedan_al_dia(ctx):
    from openpyxl import load_workbook
    from app.artifacts.office_edit import _handler
    ctx.workspace.write_bytes("a.xlsx", excel())
    _handler(ctx, {"path": "a.xlsx", "ops": [{"op": "replace", "target": "Datos!B2", "value": 100}]})
    wb = load_workbook(ctx.workspace.root / "a.xlsx", data_only=True)
    assert wb["Datos"]["B5"].value == 126 and wb["Resumen"]["A1"].value == 126


def test_una_ruta_de_fuera_del_proyecto_no_se_abre(ctx):
    from app.artifacts.office_edit import _handler
    from app.execution.tools import ToolError
    with pytest.raises(ToolError):
        _handler(ctx, {"path": "../../etc/x.docx"})
