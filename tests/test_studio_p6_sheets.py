"""P6 — hojas: libro nativo con gráfico y barras de datos, y edición de un .xlsx ajeno sin perder ninguna de sus partes."""
from __future__ import annotations

import io
import json
import zipfile

import pytest
from openpyxl import Workbook, load_workbook

from app.artifacts import aci, assemble, contract
from app.artifacts import sheet_engine as E
from app.artifacts.kinds import get
from app.artifacts.store import ArtifactStore
from app.environments import design_system as D
from app.environments import sheets_engine, xlsx_patch
from app.environments.blueprint import parse
from tests.test_studio_p2_aci import SECS

VENTAS = {"version": 2, "active": 0, "theme": D.to_content(D.resolve("swiss_minimal")), "sheets": [
    {"name": "Ventas 2026", "columns": 6, "header_rows": 1, "freeze": {"rows": 1, "cols": 1}, "filter": "A1:D5",
     "cols": [{"type": "text"}, {"type": "number", "format": "eur"}, {"type": "number", "format": "eur"}, {"type": "auto", "format": "pct"}],
     "cf": [{"range": "B2:B5", "op": "bar"}, {"range": "C2:C5", "op": "scale", "style": {"bg": "#3a7d44"}}, {"range": "D2:D5", "op": "icons"}],
     "charts": [{"kind": "bar", "title": "Por trimestre", "range": "A1:C5", "at": "G2"}],
     "rows": [["Trimestre", "Ventas", "Costes", "Margen"], ["T1", 1200.5, 800, "=(B2-C2)/B2"], ["T2", 1500, 900, "=(B3-C3)/B3"], ["T3", 900, 700, "=(B4-C4)/B4"],
              ["T4", 2100, 1100, "=(B5-C5)/B5"], ["Total", "=SUM(B2:B5)", "=SUM(C2:C5)", '=IF(B6>0,(B6-C6)/B6,0)'], ["Mejor", "=INDEX(A2:A5,MATCH(MAX(B2:B5),B2:B5,0))"]]}]}


def _store(tmp_path):
    return ArtifactStore(tmp_path / "arts")


def _x(data, nombre):
    return zipfile.ZipFile(io.BytesIO(data)).read(nombre).decode()


# ── libro nuevo ──
def test_libro_con_grafico_barras_formato_y_paneles(tmp_path):
    s = _store(tmp_path)
    a = s.create("sheet", "Ventas", VENTAS)
    data, _, nombre = s.export(a["id"], "xlsx")
    assert nombre.endswith(".xlsx") and xlsx_patch.problems(data) == []
    ws = load_workbook(io.BytesIO(data)).active
    assert ws.freeze_panes == "B2" and ws.auto_filter.ref == "A1:D5" and ws["B2"].number_format == "#,##0.00\\ €"
    assert ws["B6"].value == "=SUM(B2:B5)" and ws["B7"].value.startswith("=INDEX(") and "MATCH" in ws["B7"].value and ws["D6"].value.startswith("=IF(")
    reglas = [r.type for rs in ws.conditional_formatting for r in rs.rules]
    assert sorted(reglas) == ["colorScale", "dataBar", "iconSet"]
    g = _x(data, "xl/charts/chart1.xml")
    assert "'Ventas 2026'!$B$2:$B$5" in g and "'Ventas 2026'!$A$2:$A$5" in g and D.resolve("swiss_minimal").charts()[0][1:].upper() in g
    v = load_workbook(io.BytesIO(data), data_only=True).active          # quien no recalcula ve las cifras
    assert v["B6"].value == 5700.5 and v["B7"].value == "T4" and round(v["D2"].value, 4) == round(400.5 / 1200.5, 4)


def test_las_hojas_de_siempre_salen_igual():
    from app.artifacts.kinds.sheet import _xlsx
    ws = load_workbook(io.BytesIO(_xlsx({"columns": 2, "rows": [["a", 1], ["b", "=B1*2"]]}))).active
    assert ws.freeze_panes is None and ws["A1"].font.b is False and ws["B1"].number_format == "General" and ws.sheet_view.showGridLines is not False


@pytest.mark.parametrize("cambio, dice", [
    ({"charts": [{"kind": "radar", "range": "A1:B5"}]}, "kind"), ({"charts": [{"range": "A1:A5"}]}, "range"), ({"charts": [{"range": "A1:Z5"}]}, "range"),
    ({"freeze": {"rows": 99}}, "freeze"), ({"filter": "B5:A1"}, "revés"), ({"cols": [{"format": "[$-F800]"}]}, "format"), ({"cf": [{"range": "A1:A2", "op": "bar", "value": 3}]}, "bar")])
def test_opciones_no_validas(cambio, dice):
    c = json.loads(json.dumps(VENTAS))
    c["sheets"][0].update(cambio)
    with pytest.raises(ValueError, match=dice):
        get("sheet").validate(c)


def test_el_visor_recibe_barras_iconos_y_datos_del_grafico():
    h = E.evaluate_book(VENTAS)["sheets"][0]
    assert h["format"]["B5"]["bar"] == 1.0 and 0.4 < h["format"]["B4"]["bar"] < 0.45 and h["format"]["D4"]["icon"] == "down"
    assert h["format"]["C5"]["bg"] == "#3a7d44" and h["format"]["C4"]["bg"] == "#ffffff"
    assert h["charts"][0]["categories"] == ["T1", "T2", "T3", "T4"] and h["charts"][0]["series"][0] == {"name": "Ventas", "values": [1200.5, 1500, 900, 2100]}
    assert "charts" not in E.evaluate_book({"columns": 1, "rows": [["a"]]})["sheets"][0]


def test_meter_y_quitar_una_fila_mueve_grafico_y_filtro(tmp_path):
    from app.artifacts.gen.grid import _quitar_fila
    c = contract.dry_run("sheet", VENTAS, [{"op": "add_row", "before": 3, "values": ["T1b", 10, 5, 0]}])
    assert c["sheets"][0]["charts"][0]["range"] == "A1:C6" and c["sheets"][0]["filter"] == "A1:D6"
    c = _quitar_fila(c, 0, 3)
    assert c["sheets"][0]["charts"][0]["range"] == "A1:C5" and c["sheets"][0]["filter"] == "A1:D5"


def test_vista_de_la_hoja_con_una_operacion(tmp_path):
    s = _store(tmp_path)
    a = s.create("sheet", "x", {"columns": 3, "rows": [["m", "n"], ["a", 1], ["b", 2]]})
    b = s.patch(a["id"], a["revision"], [{"op": "sheet_view", "freeze": {"rows": 1}, "charts": [{"kind": "line", "range": "A1:B3"}]}])
    assert b["content"]["sheets"][0]["charts"][0]["kind"] == "line"
    c = s.patch(a["id"], b["revision"], [{"op": "sheet_view", "charts": None}])
    assert "charts" not in c["content"]["sheets"][0] and c["content"]["sheets"][0]["freeze"] == {"rows": 1}


@pytest.mark.parametrize("tema", D.THEME_IDS)
def test_blueprint_a_libro(tmp_path, tema):
    s = _store(tmp_path)
    bp = parse({"env_type": "sheet", "title": "Informe", "sections": SECS})
    a = aci.assemble(s, bp, aci.style_for(tema))
    c = s.get(a["id"])["content"]
    assert aci.style_of(s.get(a["id"])).theme == tema and any(h.get("charts") for h in c["sheets"])
    data, _, _ = aci.export(s, a["id"], "xlsx")
    assert xlsx_patch.problems(data) == [] and "xl/charts/chart1.xml" in zipfile.ZipFile(io.BytesIO(data)).namelist()


def test_el_agente_no_entrega_formulas_rotas(tmp_path):
    s = _store(tmp_path)
    a = s.create("sheet", "x", {"columns": 2, "rows": [[1, "=A1/0"]]})
    with pytest.raises(aci.AciError, match="B1 da #DIV/0!"):
        aci.export(s, a["id"], "xlsx")
    from app.artifacts import export_fidelity
    s.export(a["id"], "xlsx")                                       # la persona sí puede bajarla, avisada
    assert any("#DIV/0!" in w for w in export_fidelity.LAST.get()["warnings"])


# ── editar un libro ajeno ──
def _ajeno() -> bytes:
    """Un libro con lo que openpyxl no sabe conservar: segmentador, minigráficos, tabla dinámica, fórmulas compartidas, cadena de cálculo y tema propio."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Datos"
    for r in [["Mes", "Importe", "Doble", "Nota"], ["Ene", 10, None, "a"], ["Feb", 20, None, "b"], ["Mar", 30, None, "c"]]:
        ws.append(r)
    ws["B2"].number_format = ws["B3"].number_format = ws["B4"].number_format = '#,##0.00 "€"'
    ws["B5"] = "=SUM(B2:B4)"
    ws.merge_cells("F1:G2")
    wb.create_sheet("Otra")["A1"] = "=Datos!B5"
    buf = io.BytesIO()
    wb.save(buf)
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(buf.getvalue())) as z, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as o:
        for i in z.infolist():
            d = z.read(i)
            if i.filename == "xl/worksheets/sheet1.xml":
                t = d.decode()
                t = t.replace('<worksheet xmlns="', '<worksheet xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" mc:Ignorable="x14ac" xmlns:x14ac="http://schemas.microsoft.com/office/spreadsheetml/2009/9/ac" xmlns="', 1)
                for r in (2, 3, 4):
                    celda = f'<c r="C{r}"><f t="shared" ref="C2:C4" si="0">B2*2</f><v>20</v></c>' if r == 2 else f'<c r="C{r}"><f t="shared" si="0"/><v>{r * 20 - 20}</v></c>'
                    t = t.replace(f'<c r="D{r}"', celda + f'<c r="D{r}"', 1)
                t = t.replace("</worksheet>", '<extLst><ext uri="{05C60535-1F16-4fd2-B633-F4F36F0B64E0}" xmlns:x14="http://schemas.microsoft.com/office/spreadsheetml/2009/9/main"><x14:sparklineGroups xmlns:xm="http://schemas.microsoft.com/office/excel/2006/main">'
                              '<x14:sparklineGroup><x14:sparklines><x14:sparkline><xm:f>Datos!B2:B4</xm:f><xm:sqref>H2</xm:sqref></x14:sparkline></x14:sparklines></x14:sparklineGroup></x14:sparklineGroups></ext></extLst></worksheet>')
                d = t.encode()
            elif i.filename == "xl/_rels/workbook.xml.rels":
                d = d.replace(b"</Relationships>", b'<Relationship Id="rId90" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/calcChain" Target="calcChain.xml"/>'
                              b'<Relationship Id="rId91" Type="http://schemas.microsoft.com/office/2007/relationships/slicerCache" Target="slicerCaches/slicerCache1.xml"/></Relationships>')
            elif i.filename == "[Content_Types].xml":
                d = d.replace(b"</Types>", b'<Override PartName="/xl/calcChain.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.calcChain+xml"/></Types>')
            o.writestr(i, d)
        o.writestr("xl/calcChain.xml", '<?xml version="1.0"?><calcChain xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><c r="B5" i="1"/><c r="C2"/><c r="C3"/><c r="C4"/><c r="A1" i="2"/></calcChain>')
        o.writestr("xl/slicerCaches/slicerCache1.xml", "<slicerCacheDefinition/>")
        o.writestr("xl/pivotTables/pivotTable1.xml", "<pivotTableDefinition/>")
    return out.getvalue()


def _partes(data):
    z = zipfile.ZipFile(io.BytesIO(data))
    return {n: z.read(n) for n in z.namelist()}


def test_editar_conserva_todas_las_partes():
    a = _ajeno()
    b = xlsx_patch.patch(a, {0: {"B3": 25, "D4": "nuevo & <raro>", "E2": "=B2+1"}}, {0: {"B5": 65, "E2": 11}})
    pa, pb = _partes(a), _partes(b)
    assert list(pa) == list(pb) and {n for n in pa if pa[n] != pb[n]} == {"xl/worksheets/sheet1.xml", "xl/workbook.xml"}
    assert "sparklineGroup" in pb["xl/worksheets/sheet1.xml"].decode() and b'mc:Ignorable="x14ac"' in pb["xl/worksheets/sheet1.xml"]
    ws, v = load_workbook(io.BytesIO(b))["Datos"], load_workbook(io.BytesIO(b), data_only=True)["Datos"]
    assert ws["B3"].value == 25 and ws["B3"].number_format == '#,##0.00 "€"' and ws["D4"].value == "nuevo & <raro>" and ws["E2"].value == "=B2+1"
    assert v["B5"].value == 65 and v["E2"].value == 11 and b'fullCalcOnLoad="1"' in pb["xl/workbook.xml"] and xlsx_patch.problems(b) == []


def test_formula_compartida_y_cadena_de_calculo():
    b = xlsx_patch.patch(_ajeno(), {0: {"C2": 7}})                     # C2 llevaba el texto de las tres
    ws = load_workbook(io.BytesIO(b))["Datos"]
    assert [ws[f"C{r}"].value for r in (2, 3, 4)] == [7, "=B3*2", "=B4*2"]
    cc = _partes(b)["xl/calcChain.xml"].decode()
    assert 'r="C2"' not in cc and 'r="C3"' in cc and 'r="A1"' in cc
    b = xlsx_patch.patch(_ajeno(), {0: {"B5": 1, "C2": 1, "C3": 1, "C4": 1}, 1: {"A1": 1}})
    p = _partes(b)
    assert "xl/calcChain.xml" not in p and b"calcChain" not in p["[Content_Types].xml"] and b"calcChain" not in p["xl/_rels/workbook.xml.rels"]
    assert [x for x in xlsx_patch.problems(b) if "slicer" not in x] == []


def test_lo_que_no_se_puede_cambiar_se_dice():
    with pytest.raises(xlsx_patch.PatchError, match="combinada"):
        xlsx_patch.patch(_ajeno(), {0: {"G2": 1}})
    with pytest.raises(xlsx_patch.PatchError, match="no existe la pestaña"):
        xlsx_patch.patch(_ajeno(), {7: {"A1": 1}})
    for basura in (b"PK\x03\x04nada", b"", b"hola"):
        with pytest.raises(xlsx_patch.PatchError):
            xlsx_patch.patch(basura, {0: {"A1": 1}})


def test_validador_encuentra_lo_roto():
    b = xlsx_patch.patch(_ajeno(), {0: {"E2": "=#REF!+1", "E3": "=NoEsta!A1", "E4": "=1/0"}}, {0: {"E4": "#DIV/0!"}})
    p = " ".join(xlsx_patch.problems(b))
    assert "E2: #REF!" in p and "«NoEsta», que no existe" in p and "E4: #DIV/0!" in p
    roto = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(_ajeno())) as z, zipfile.ZipFile(roto, "w") as o:
        for n in z.namelist():
            if n != "xl/worksheets/sheet2.xml":
                o.writestr(n, z.read(n))
    assert any("falta xl/worksheets/sheet2.xml" in x for x in xlsx_patch.problems(roto.getvalue()))
    assert xlsx_patch.problems(b"no") and xlsx_patch.problems(_ajeno()) == []


def test_importar_editar_y_bajar_el_mismo_archivo(tmp_path):
    from app.artifacts.importers import import_file
    from app.artifacts.kinds.sheet import ORIGINAL
    a, s = _ajeno(), _store(tmp_path)
    imp = import_file("ventas.xlsx", a)
    art = s.create("sheet", imp["title"], imp["content"])
    s.add_asset(art["id"], ORIGINAL, a)
    assert s.export(art["id"], "xlsx")[0] == a                             # sin cambios: el mismo archivo, byte a byte
    b = s.patch(art["id"], art["revision"], [{"op": "cell_set", "ref": "Datos!B2", "value": 100}])
    data = s.export(art["id"], "xlsx")[0]
    pa, pb = _partes(a), _partes(data)
    assert {n for n in pa if pa[n] != pb[n]} <= {"xl/worksheets/sheet1.xml", "xl/worksheets/sheet2.xml", "xl/workbook.xml"} and set(pa) == set(pb)
    v = load_workbook(io.BytesIO(data), data_only=True)
    assert v["Datos"]["B5"].value == 150 and v["Datos"]["C2"].value == 200 and v["Otra"]["A1"].value == 150
    s.patch(art["id"], b["revision"], [{"op": "sheet_add", "name": "Mía"}])    # ya no es solo cambiar celdas: libro nuevo, completo
    assert load_workbook(io.BytesIO(s.export(art["id"], "xlsx")[0])).sheetnames == ["Datos", "Otra", "Mía"]


def test_ancho_y_chino():
    assert sheets_engine._width("中文", None) == 4 and assemble._num_format([[0, 1], [0, 2.5]], 1) == "dec"
