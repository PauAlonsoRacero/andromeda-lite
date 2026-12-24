"""ART2-011: motor de hojas v2 — pestañas, Hoja!A1, tipos, formato condicional, lista cerrada de funciones, ciclos, migración v1, sin eval.
Proveedor falso: no hay modelo; todo sobre temporales."""
import copy
import datetime as dt
import io
import re
import time
from pathlib import Path

import pytest

from app.artifacts import sheet_engine as E
from app.artifacts.kinds import ExportError
from app.artifacts.kinds import sheet as sh
from app.artifacts.store import ArtifactStore

RAIZ = Path(__file__).resolve().parents[1]


@pytest.fixture
def st(tmp_path):
    return ArtifactStore(tmp_path / "art")


def v1(rows):
    return {"columns": max(len(r) for r in rows), "rows": rows}


def ev(rows, today=None):
    return E.evaluate_book(v1(rows), today)["sheets"][0]["values"]


# ───── corpus de referencia: presupuesto de tres pestañas (valores calculados a mano) ─────
def test_presupuesto_tres_pestanas_calcula_como_el_corpus():
    t = copy.deepcopy(sh.Sheet.templates["presupuesto3"])
    sh.Sheet().validate(t)
    r = E.evaluate_book(t)
    assert [s["name"] for s in r["sheets"]] == ["Ingresos", "Gastos", "Resumen"] and r["active"] == 2 and r["cycles"] == []
    ing, gas, res = (s["values"] for s in r["sheets"])
    assert ing[5][2] == 1800 + 200 + 1800 + 0 == 3800
    assert gas[5][2] == 800 + 300 + 800 + 320 == 2220
    assert [row[1] for row in res[1:]] == [3800, 2220, 1580, round(1580 / 3800, 10), 1600, 320]
    assert r["sheets"][2]["format"] == {}                       # ahorro positivo: la regla «<0» no se activa


def test_formato_condicional_declarativo_primera_regla_gana():
    s = {"columns": 2, "rows": [["a", 5], ["b", -3], ["c", "txt"]], "cf": [
        {"range": "B1:B3", "op": "lt", "value": 0, "style": {"bg": "red", "bold": True}},
        {"range": "B1:B3", "op": "gt", "value": 1, "style": {"bg": "#00ff00"}},
        {"range": "A1:A3", "op": "contains", "value": "B", "style": {"color": "blue"}}]}
    doc = {"version": 2, "sheets": [dict(s, name="H")]}
    sh.Sheet().validate(doc)
    f = E.evaluate_book(doc)["sheets"][0]["format"]
    assert f["B2"] == {"bg": "#f8d7da", "bold": True} and f["B1"] == {"bg": "#00ff00"} and "B3" not in f and f["A2"] == {"color": "#084298"}


@pytest.mark.parametrize("rule", [
    {"range": "A1", "op": "formula", "value": "=1", "style": {"bg": "red"}},                 # operador no declarativo
    {"range": "A1", "op": "gt", "value": 1, "style": {"bg": "url(javascript:x)"}},              # color no válido
    {"range": "A1", "op": "gt", "value": 1, "style": {"bg": "red", "onclick": "x"}},           # clave desconocida
    {"range": "AA1", "op": "gt", "value": 1, "style": {"bg": "red"}},                           # fuera de A–Z
    {"range": "A1", "op": "gt", "style": {"bg": "red"}}])                                       # sin valor
def test_formato_condicional_rechaza_lo_no_declarativo(rule):
    with pytest.raises(ValueError):
        sh.Sheet().validate({"version": 2, "sheets": [{"name": "H", "columns": 2, "rows": [[1, 2]], "cf": [rule]}]})


# ───── funciones (valores conocidos de Excel) ─────
def test_funciones_logicas_busqueda_y_condicionales():
    rows = [["Ana", 10, "x"], ["Luis", 20, "y"], ["Eva", 30, "x"], ["Ana", 5, "y"],
            ['=IF(B1>5,"alto","bajo")', '=IFERROR(1/0,"err")', '=VLOOKUP("Eva",A1:B4,2,FALSE)', '=XLOOKUP("Luis",A1:A4,B1:B4)', '=XLOOKUP("Zoe",A1:A4,B1:B4,"nada")'],
            ["=SUMIF(A1:A4,\"Ana\",B1:B4)", '=SUMIFS(B1:B4,A1:A4,"Ana",C1:C4,"y")', '=COUNTIF(B1:B4,">=10")', '=COUNTIFS(A1:A4,"Ana",B1:B4,"<8")', '=COUNTIF(A1:A4,"?u*")'],
            ["=INDEX(A1:B4,3,2)", '=MATCH("Eva",A1:A4,0)', "=INDEX(B1:B4,MATCH(MAX(B1:B4),B1:B4,0))", '=VLOOKUP(25,B1:B4,1,TRUE)', '=IFS(B1>100,"a",B1>5,"b")'],
            ['=AND(B1>5,B2>5)', '=OR(B1>50,B2>50)', '=NOT(B1>5)', '=AVERAGEIF(A1:A4,"Ana",B1:B4)', '=XLOOKUP(25,B1:B4,A1:A4,"-",-1)']]
    v = ev(rows)
    assert v[4] == ["alto", "err", 30, 20, "nada"]
    assert v[5] == [15, 5, 3, 1, 1]                              # «?u*» solo casa con «Luis»
    assert v[6] == [30, 3, 30, 20, "b"]
    assert v[7] == [True, False, False, 7.5, "Luis"]


def test_fechas_y_texto():
    v = ev([["=DATE(2024,2,29)", "=YEAR(A1)", "=MONTH(A1)", "=DAY(A1)", "=EDATE(A1,12)", "=EOMONTH(A1,0)", "=WEEKDAY(A1)", '=DATEDIF(A1,DATE(2026,2,28),"Y")'],
            ['=TEXT(A1,"dd/mm/yyyy")', '=LEFT("hola",2)&"!"', '=RIGHT("hola",3)', '=MID("abcdef",2,3)', "=LEN(\"añb\")", '=UPPER("a")&LOWER("B")', '=TRIM("  a   b ")',
             '=SUBSTITUTE("a-b-c","-","+",2)'],
            ['=TEXTJOIN(",",TRUE,"a","","b")', '=FIND("c","abc")', '=VALUE("12")+1', '=TODAY()', '=DAYS(DATE(2024,3,1),DATE(2024,2,1))']],
           today=dt.date(2026, 12, 7))
    assert v[0][1:4] == [2024, 2, 29] and v[0][0] == 45351
    assert v[0][4] == E.F.date_to_serial(dt.date(2025, 2, 28)) and v[0][5] == 45351 and v[0][6] == 5 and v[0][7] == 1
    assert v[1] == ["29/02/2024", "ho!", "ola", "bcd", 3, "Ab", "a b", "a-b+c"]
    assert v[2] == ["a,b", 3, 13, E.F.date_to_serial(dt.date(2026, 12, 7)), 29]


def test_aritmetica_precedencia_y_errores():
    v = ev([["=2^3^2", "=-2^2", "=50%", "=1+2*3", '="a"&1', "=1=1", "=ROUND(2.675,2)", "=10/4"], ["=1/0", "=B2", "=ZZ9", "=SUM(1,2", "=FOO(1)", "=G2+1", "x", "=A2+1"]])
    assert v[0] == [64, 4, 0.5, 7, "a1", True, 2.68, 2.5]
    assert v[1][0] == "#DIV/0!" and v[1][1] == "#REF!" and v[1][2] == "#NAME?" and v[1][3] == "#ERR!" and v[1][4] == "#NAME?" and v[1][5] == "#VALUE!"
    assert v[1][7] == "#DIV/0!"


def test_alias_espanol_y_separador_punto_y_coma():
    assert ev([[1, 2, "=SUMA(A1:B1;3)", '=SI(A1>0;"si";"no")']])[0][2:] == [6, "si"]


# ───── ciclos ─────
def test_ciclos_detectados_sin_tumbar_el_libro():
    doc = {"version": 2, "sheets": [{"name": "A", "columns": 2, "rows": [["=B1", "=A1", 5, "=C1+1"], ["=Z!A1"]]},
                                    {"name": "Z", "columns": 1, "rows": [["=A!A2"]]}]}
    doc["sheets"][0]["columns"] = 4
    r = E.evaluate_book(doc)
    a = r["sheets"][0]["values"]
    assert a[0][:2] == ["#REF!", "#REF!"] and a[0][2] == 5 and a[0][3] == 6               # el ciclo no contamina lo independiente
    assert a[1][0] == "#REF!" and r["sheets"][1]["values"][0][0] == "#REF!" and "A!A1" in r["cycles"] and "Z!A1" in r["cycles"]


def test_cadena_larga_no_agota_la_pila():
    rows = [[1]] + [[f"=A{i}+1"] for i in range(1, 500)]
    assert ev(rows)[-1] == [500]


def test_referencia_a_pestana_inexistente_es_ref():
    d = {"version": 2, "sheets": [{"name": "A", "columns": 1, "rows": [["=Nada!A1"], ["='Mi hoja'!A1"]]}]}
    assert [r[0] for r in E.evaluate_book(d)["sheets"][0]["values"]] == ["#REF!", "#REF!"]


# ───── sin eval ─────
@pytest.mark.parametrize("f", ["=__import__('os').system('x')", "=open('x')", "=A1.__class__", "=().__class__", "=1;2", "=[1]Hoja!A1",
                               "=WEBSERVICE(\"http://x\")", "=HYPERLINK(\"x\")", "=INDIRECT(\"A1\")", "=cmd|' /C calc'!A0", "=EXEC(1)"])
def test_nada_se_ejecuta_y_no_es_formula_soportada(f):
    assert not E.formula_supported(f)
    v = ev([[f]])[0][0]
    assert isinstance(v, str) and v.startswith("#")


def test_el_codigo_del_motor_no_usa_eval_ni_ast():
    for n in ("sheet_engine.py", "sheet_functions.py"):
        src = (RAIZ / "backend/app/artifacts" / n).read_text(encoding="utf-8")
        assert not re.search(r"(?<![\w.])(eval|exec|compile|__import__|getattr|subprocess|os\.system)\s*\(", src), n
        assert "import ast" not in src


def test_formulas_largas_y_anidadas_se_rechazan_sin_recursion():
    assert ev([["=" + "(" * 200 + "1" + ")" * 200]])[0][0] == "#ERR!"
    assert ev([["=" + "1+" * 2000 + "1"]])[0][0] == "#ERR!"


# ───── tipos de celda ─────
def test_tipos_de_celda_validan_desde_la_cabecera():
    base = {"name": "H", "columns": 3, "header_rows": 1, "cols": [{"type": "number"}, {"type": "date"}, {"type": "select", "options": ["a", "b"]}]}
    ok = dict(base, rows=[["N", "F", "S"], [1, "2026-01-31", "a"], ["=A2*2", "", ""]])
    sh.Sheet().validate({"version": 2, "sheets": [ok]})
    for bad in ([["N", "F", "S"], ["x", "", ""]], [["N", "F", "S"], [1, "31/01/2026", ""]], [["N", "F", "S"], [1, "", "c"]]):
        with pytest.raises(ValueError):
            sh.Sheet().validate({"version": 2, "sheets": [dict(base, rows=bad)]})
    with pytest.raises(ValueError):                              # un select con comas no cabe en la validación de Excel
        sh.Sheet().validate({"version": 2, "sheets": [dict(base, cols=[{"type": "select", "options": ["a,b"]}], rows=[["a"]])]})


def test_fechas_como_iso_operan_y_se_muestran_en_columnas_de_fecha():
    d = {"version": 2, "sheets": [{"name": "H", "columns": 3, "header_rows": 1, "cols": [{"type": "date"}, {"type": "date"}],
                                   "rows": [["ini", "fin", "dias"], ["2026-01-01", "=EDATE(A2,1)", "=B2-A2"]]}]}
    v = E.evaluate_book(d)["sheets"][0]["values"][1]
    assert v == ["2026-01-01", "2026-02-01", 31]


# ───── v1: se abre y se guarda sin cambios; migración sin pérdida ─────
def test_v1_se_abre_y_guarda_sin_cambios(st):
    c = {"columns": 3, "rows": [["Concepto", "Importe", ""], ["Alquiler", 800, ""], ["Total", "=SUM(B2:B2)", "'=literal"]]}
    a = st.create("sheet", "v1", copy.deepcopy(c))
    assert a["content"] == c and st.get(a["id"])["content"] == c
    a2 = st.patch(a["id"], a["revision"], [{"op": "cell_set", "ref": "B2", "value": 900}])
    assert "sheets" not in a2["content"] and a2["content"]["rows"][1][1] == 900
    assert E.evaluate(a2["content"])[2][1] == 900 and E.evaluate(a2["content"])[2][2] == "=literal"
    data, mime, name = st.export(a["id"], "json")
    assert b'"spec"' in data


def test_migracion_v1_a_v2_sin_perdida_por_operacion(st):
    c = {"columns": 2, "rows": [["a", 1], ["=B1*2", ""]]}
    a = st.create("sheet", "m", copy.deepcopy(c))
    a2 = st.patch(a["id"], a["revision"], [{"op": "sheet_add", "name": "Datos"}, {"op": "cell_set", "ref": "Datos!B2", "value": 7},
                                           {"op": "cell_set", "ref": "A3", "value": "=Datos!B2+1"}])
    s = a2["content"]
    assert s["version"] == 2 and "rows" not in s and [x["name"] for x in s["sheets"]] == ["Hoja1", "Datos"]
    assert s["sheets"][0]["rows"][:2] == c["rows"] and E.migrate_v1(c)["sheets"][0]["rows"] == c["rows"]
    vals = E.evaluate_book(s)["sheets"]
    assert vals[0]["values"][1][0] == 2 and vals[0]["values"][2][0] == 8 and vals[1]["values"][1][1] == 7
    assert E.migrate_v1(s) == s                                   # idempotente sobre v2
    # la historia no se reescribe: la revisión 1 sigue siendo v1
    assert st.revision_content(a["id"], 1) == c


def test_renombrar_pestana_reescribe_las_formulas(st):
    a = st.create("sheet", "r", copy.deepcopy(sh.Sheet.templates["presupuesto3"]))
    a2 = st.patch(a["id"], a["revision"], [{"op": "sheet_rename", "from": "Gastos", "to": "Mi gasto"}])
    f = a2["content"]["sheets"][2]["rows"][2][1]
    assert f == "='Mi gasto'!C6"
    assert E.evaluate_book(a2["content"])["sheets"][2]["values"][2][1] == 2220
    with pytest.raises(Exception):
        st.patch(a["id"], a2["revision"], [{"op": "sheet_rename", "from": "Ingresos", "to": "mi gasto"}])      # duplicada sin distinguir mayúsculas


def test_operaciones_de_agente_validan(st):
    a = st.create("sheet", "o", copy.deepcopy(sh.Sheet.templates["presupuesto3"]))
    for ops in ([{"op": "cell_set", "ref": "Nada!A1", "value": 1}], [{"op": "cell_set", "ref": "Ingresos!C2", "value": "abc"}],
                [{"op": "sheet_remove", "name": "Nada"}], [{"op": "cf_set", "rules": [{"range": "A1", "op": "gt", "value": 1, "style": {"bg": "zzz"}}]}]):
        with pytest.raises(Exception):
            st.patch(a["id"], a["revision"], ops)
    ok = st.patch(a["id"], a["revision"], [{"op": "col_type", "sheet": "Resumen", "column": "B", "type": "number"}, {"op": "sheet_active", "name": "Gastos"}])
    assert ok["content"]["active"] == 1 and ok["content"]["sheets"][2]["cols"][1] == {"type": "number"}


# ───── exportación ─────
def test_xlsx_multipestana_verificado_con_formulas_y_cf(st):
    from openpyxl import load_workbook
    d = copy.deepcopy(sh.Sheet.templates["presupuesto3"])
    d["sheets"][1]["cols"][1] = {"type": "select", "options": ["2026-01", "2026-02"]}
    d["sheets"][2]["rows"].append(["x", '=XLOOKUP("Alquiler",Gastos!A2:A5,Gastos!C2:C5)'])
    a = st.create("sheet", "x", d)
    data, mime, name = st.export(a["id"], "xlsx")
    wb = load_workbook(io.BytesIO(data))
    assert wb.sheetnames == ["Ingresos", "Gastos", "Resumen"]
    assert wb["Resumen"]["B2"].value == "=Ingresos!C6" and wb["Resumen"]["B8"].value == "=_xlfn.XLOOKUP(\"Alquiler\",Gastos!A2:A5,Gastos!C2:C5)"
    assert len(wb["Resumen"].conditional_formatting) == 1 and len(wb["Gastos"].data_validations.dataValidation) == 1
    csv = st.export(a["id"], "csv")[0].decode()
    assert csv.splitlines()[0] == "Concepto,Valor"


def test_xlsx_no_exporta_formulas_vivas_peligrosas(st):
    from openpyxl import load_workbook
    a = st.create("sheet", "p", {"columns": 2, "rows": [['=WEBSERVICE("http://x")', "=cmd|' /C calc'!A0"], ["'=1+1", "=SUM(A2:A2)"]]})
    wb = load_workbook(io.BytesIO(st.export(a["id"], "xlsx")[0]))
    ws = wb.active
    assert ws["A1"].data_type == "s" and ws["B1"].data_type == "s" and ws["A2"].value == "=1+1" and ws["A2"].data_type == "s" and ws["B2"].data_type == "f"


def test_exportacion_falla_si_no_se_puede_verificar(monkeypatch, st):
    import openpyxl
    a = st.create("sheet", "v", {"columns": 1, "rows": [[1]]})
    real = openpyxl.load_workbook
    monkeypatch.setattr(openpyxl, "load_workbook", lambda *x, **k: (_ for _ in ()).throw(ValueError("roto")))
    with pytest.raises(ExportError):
        st.export(a["id"], "xlsx")
    monkeypatch.setattr(openpyxl, "load_workbook", real)


# ───── rendimiento (G-11): 500×26 con 13 000 fórmulas ─────
def test_rendimiento_500x26_con_formulas():
    rows = [[(r + 1) * (c + 1) if c < 2 else f"=A{r + 1}+B{r + 1}*{c}" for c in range(26)] for r in range(500)]
    rows[499][25] = '=SUMIF($A$1:$A$500,">100",$B$1:$B$500)'
    t0 = time.perf_counter()
    r = E.evaluate_book({"columns": 26, "rows": rows})
    dt_ = time.perf_counter() - t0
    print(f"\nART2-011 rendimiento: 500x26 (13000 celdas, 12000 fórmulas) evaluate_book = {dt_:.3f}s")
    assert r["sheets"][0]["values"][1][2] == 2 + 4 * 2 and dt_ < 10
