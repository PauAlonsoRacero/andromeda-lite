"""FIX-EXPORT — fallos hallados por el kit de pruebas reales (artifacts_real): PDF largo, informe de fidelidad en sheet/data/page, título en md."""
import json

import pytest

from app.artifacts import export_fidelity
from app.artifacts.kinds import ExportError, data, docs, page, sheet

_W = "revisión trimestral de seguridad controles accesos registros incidentes parches inventario copias continuidad proveedores formación".split()


def _par(n: int) -> str:
    return " ".join(_W[(n + i) % len(_W)] for i in range(40)) + f" ({n})."


def _doc_largo() -> dict:
    bl: list[dict] = []
    for s in range(1, 4):
        bl.append({"type": "heading", "level": 2, "text": f"Sección {s}"})
        bl += [{"type": "paragraph", "text": f"{s}.{i}. " + _par(s * 10 + i)} for i in range(1, 11)]
    return {"title": "Informe extenso de seguridad", "blocks": bl}


# ── 1. PDF de documento largo: el nº de página no puede partir un párrafo que cruza el salto ───────────────────────────────────
def test_pdf_documento_largo_se_exporta_y_verifica(tmp_path):
    spec = _doc_largo()
    out, mime, _ = docs.Docs().export({"content": spec, "title": spec["title"]}, "pdf", tmp_path)
    rep = export_fidelity.take_report()
    assert mime == "application/pdf" and rep and rep["verified"] and rep["format"] == "pdf"
    from pypdf import PdfReader
    import io
    assert len(PdfReader(io.BytesIO(out)).pages) >= 3                       # cruza saltos de página de verdad


def test_extract_text_pdf_quita_solo_el_numero_de_pie():
    # el pie es EXACTAMENTE «n» en la primera (reportlab) o última línea de la página n; un número del cuerpo no se toca
    assert export_fidelity._pdf_page_text(2, "2\nhola mundo\n") == "hola mundo"
    assert export_fidelity._pdf_page_text(2, "hola mundo\n2\n") == "hola mundo"
    assert export_fidelity._pdf_page_text(2, "2024\nhola\n") == "2024\nhola"          # no es el nº de página
    assert export_fidelity._pdf_page_text(3, "hola\n2\n") == "hola\n2"
    assert export_fidelity._pdf_page_text(1, "") == ""


def test_pdf_sigue_detectando_perdida_real(tmp_path):
    spec = {"title": "T", "blocks": [{"type": "paragraph", "text": "texto que sí está"}]}
    out, _, _ = docs.Docs().export({"content": spec, "title": "T"}, "pdf", tmp_path)
    with pytest.raises(ExportError):
        export_fidelity.finish("docs", {**spec, "blocks": spec["blocks"] + [{"type": "paragraph", "text": "texto inventado ausente"}]}, "pdf", out)


# ── 3. md lleva el título ──────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_md_incluye_el_titulo(tmp_path):
    spec = {"title": "Plan de pruebas", "blocks": [{"type": "paragraph", "text": "cuerpo"}]}
    out, _, _ = docs.Docs().export({"content": spec, "title": "Plan de pruebas"}, "md", tmp_path)
    assert out.decode().startswith("# Plan de pruebas\n")


def test_md_no_duplica_el_titulo_si_ya_es_el_primer_encabezado(tmp_path):
    spec = {"title": "Plan", "blocks": [{"type": "heading", "level": 1, "text": "Plan"}, {"type": "paragraph", "text": "x"}]}
    out, _, _ = docs.Docs().export({"content": spec, "title": "Plan"}, "md", tmp_path)
    assert out.decode().count("# Plan") == 1


def test_md_respeta_show_title_false(tmp_path):                                  # documentos creados desde markdown: el título ya es un bloque
    spec = {"title": "Plan", "show_title": False, "blocks": [{"type": "paragraph", "text": "x"}]}
    out, _, _ = docs.Docs().export({"content": spec, "title": "Plan"}, "md", tmp_path)
    assert "# Plan" not in out.decode()


# ── 2. informe de fidelidad en sheet / data / page ─────────────────────────────────────────────────────────────────────────────────
SHEET_V1 = {"columns": 3, "rows": [["Producto", "Cantidad", "Total"], ["Lápiz", 3, "=B2*2"], ["Cuaderno", 5, "=B3*2"], ["'=nota", "texto", None]]}
SHEET_V2 = {"version": 2, "active": 1, "sheets": [{"name": "Datos", "columns": 2, "rows": [["Nombre", "Valor"], ["Alfa", 1]]},
                                                  {"name": "Resumen", "columns": 2, "rows": [["Concepto", "Importe"], ["Total", "=1+2"]]}]}


@pytest.mark.parametrize("fmt", ["xlsx", "csv"])
@pytest.mark.parametrize("content", [SHEET_V1, SHEET_V2], ids=["v1", "v2"])
def test_sheet_emite_informe_de_fidelidad(tmp_path, fmt, content):
    export_fidelity.take_report()
    out, _, _ = sheet.Sheet().export({"content": content, "title": "h"}, fmt, tmp_path)
    rep = export_fidelity.take_report()
    assert rep is not None and rep["verified"] and rep["kind"] == "sheet" and rep["format"] == fmt and rep["size"] == len(out)
    assert rep["fingerprint"]["kind"] == "sheet"


def test_sheet_csv_declara_formulas_y_pestaña_activa(tmp_path):
    export_fidelity.take_report()
    sheet.Sheet().export({"content": SHEET_V2, "title": "h"}, "csv", tmp_path)
    rep = export_fidelity.take_report()
    txt = " | ".join(rep["declared"])
    assert "fórmulas" in txt and "pestaña activa" in txt


def test_sheet_csv_detecta_celdas_perdidas():
    with pytest.raises(ExportError):
        export_fidelity.finish("sheet", SHEET_V1, "csv", b"Producto,Cantidad\n")


def test_data_csv_emite_informe(tmp_path):
    export_fidelity.take_report()
    (tmp_path / "data_cache.json").write_text(json.dumps({"widgets": [{"title": "Total", "query": "SELECT 1", "updated_at": "2026-01-01", "columns": ["total"], "rows": [[42]]}]}), encoding="utf-8")
    out, _, _ = data.Data().export({"content": {"source": "v.csv", "widgets": []}, "title": "d"}, "csv", tmp_path)
    rep = export_fidelity.take_report()
    assert rep and rep["verified"] and rep["kind"] == "data" and rep["format"] == "csv" and b"Total" in out


def test_data_csv_sin_cache_avisa(tmp_path):
    export_fidelity.take_report()
    data.Data().export({"content": {"source": "v.csv", "widgets": []}, "title": "d"}, "csv", tmp_path)
    rep = export_fidelity.take_report()
    assert rep and any("sin datos" in w for w in rep["warnings"])


def test_page_html_emite_informe_y_declara_scripts(tmp_path):
    export_fidelity.take_report()
    content = page.Page().templates["contador"]
    out, _, _ = page.Page().export({"content": content, "title": "p"}, "html", tmp_path)
    rep = export_fidelity.take_report()
    assert rep and rep["verified"] and rep["kind"] == "page" and rep["format"] == "html"
    assert any("inerte" in d for d in rep["declared"]) and b"Contador" in out


def test_page_html_sin_scripts_no_declara_nada(tmp_path):
    export_fidelity.take_report()
    page.Page().export({"content": page.Page().templates["vacia"], "title": "p"}, "html", tmp_path)
    rep = export_fidelity.take_report()
    assert rep and rep["verified"] and not rep["declared"]


# ── 5. design: png/pdf se anuncian con su condición real y fallan con un error claro ───────────────────────────────────────────────
def test_design_anuncia_la_condicion_de_png_y_pdf():
    from app.artifacts import tools
    d = tools.export_description()
    assert "png (solo artboards con capas" in d and "pdf (solo artboards con capas" in d
    assert "docx" in d and "(solo" not in d.split("docs:")[1].split(";")[0]      # los demás tipos no cambian


def test_design_png_sin_capas_da_error_claro(tmp_path):
    from app.artifacts.kinds import design
    c = {"tokens": {}, "artboards": [{"id": "a1", "kind": "svg", "name": "A", "width": 100, "height": 100,
                                       "source": '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100"><rect width="100" height="100"/></svg>'}]}
    with pytest.raises(ExportError, match="solo para artboards con capas"):
        design.Design().export({"content": c, "title": "d"}, "png", tmp_path)


def test_ruta_de_tipos_incluye_format_notes():
    import inspect
    from app.routes import art
    assert "format_notes" in inspect.getsource(art)


def test_csv_con_comillas_y_celda_peligrosa_se_verifica(tmp_path):                      # hallado por artifacts_real (imp_csv_inyeccion_de_formulas)
    c = {"columns": 2, "rows": [["Nota", "'=HYPERLINK(\"http://evil.example\",\"x\")"], ["Dato \"citado\"", 1]]}
    export_fidelity.take_report()
    out, _, _ = sheet.Sheet().export({"content": c, "title": "h"}, "csv", tmp_path)
    assert export_fidelity.take_report()["verified"] and b"'=HYPERLINK" in out


def test_extract_text_csv_devuelve_celdas():
    assert export_fidelity.extract_text("csv", b'a,"b ""q"" c"\n1,2\n').split("\n") == ["a", 'b "q" c', "1", "2"]
