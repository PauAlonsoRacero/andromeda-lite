"""P26: especificar → construir → validar. Abre cada formato con su biblioteca; casos del maestro."""
import asyncio
import json

import pytest

from app.core.docgen import from_markdown as fm, render, schemas
from app.core.docgen.pipeline import generate
from app.core.docgen.validate import validate_output

DOC = {"title": "Informe", "lang": "es", "blocks": [
    {"type": "heading", "level": 1, "text": "Resumen"},
    {"type": "paragraph", "text": "Texto con **negrita**, *cursiva*, acentos ñandú y 中文。 " + "palabra " * 60},
    {"type": "list", "ordered": True, "items": ["Uno", {"text": "Uno punto uno", "level": 1}, "Dos"]},
    {"type": "table", "header": ["Nombre", "Nota"], "rows": [["García, Ana", 9], ["Pérez, Luis", 7]]},
    {"type": "page_break"}, {"type": "code", "text": "print('hola')", "language": "python"}]}


def test_esquemas_rechazan_campos_y_limites():
    assert schemas.validate(DOC, schemas.DOC_SPEC) == []
    malo = {"title": "x", "blocks": [{"type": "heading", "level": 9, "text": "x", "extra": 1}], "otro": 1}
    errs = schemas.validate(malo, schemas.DOC_SPEC)
    assert any("otro" in e for e in errs) and any("extra" in e for e in errs) and any("máximo 3" in e for e in errs)


def test_docx(tmp_path):
    from docx import Document
    p = tmp_path / "a.docx"
    render.render_docx(DOC, p)
    d = Document(str(p))
    textos = "\n".join(x.text for x in d.paragraphs)
    assert "ñandú" in textos and "中文" in textos and d.tables[0].cell(1, 0).text == "García, Ana"
    assert any(x.style.name.startswith("List Number") for x in d.paragraphs)
    assert validate_output(p) == []


def test_pdf_linea_de_300_se_ajusta_y_unicode(tmp_path):
    import pypdfium2 as pdfium
    larga = "x" * 20 + " ".join(f"pal{i}" for i in range(60))
    spec = {"title": "T", "blocks": [{"type": "paragraph", "text": larga}, {"type": "paragraph", "text": "acentos áéíóú ñ"}]}
    p = tmp_path / "a.pdf"
    render.render_pdf(spec, p)
    txt = pdfium.PdfDocument(str(p))[0].get_textpage().get_text_range()
    assert "pal59" in txt and "áéíóú" in txt                  # no se corta: se ajusta
    p2 = tmp_path / "zh.pdf"
    render.render_pdf({"title": "中文", "blocks": [{"type": "paragraph", "text": "这是中文文本"}]}, p2)
    assert validate_output(p2) == []


def test_xlsx_suma_declarada_tipos_y_formula_externa_neutralizada(tmp_path):
    from openpyxl import load_workbook
    spec = {"sheets": [{"name": "Ventas", "header": ["Producto", "Unidades"], "freeze_header": True,
                        "rows": [["lápiz", 42], ["goma", "7"], ["=HYPERLINK(\"http://x\")", 1], ["Total", {"formula": "=SUM(B2:B4)"}]],
                        "formats": {"B": "#,##0"}, "chart": {"kind": "bar", "title": "U", "x_col": 1, "y_cols": [2]}}]}
    p = tmp_path / "a.xlsx"
    render.render_xlsx(spec, p)
    ws = load_workbook(str(p)).active
    assert ws["B3"].value == 7 and ws["B5"].value == "=SUM(B2:B4)" and ws["B5"].data_type == "f"
    assert ws["A4"].data_type != "f" and ws.freeze_panes == "A2"
    assert validate_output(p) == []


def test_pptx_layouts_y_grafico(tmp_path):
    from pptx import Presentation
    spec = {"title": "Deck", "theme": {"primary": "#3B5BDB"}, "slides": [
        {"layout": "title", "title": "Andromeda", "subtitle": "Local"},
        {"layout": "bullets", "title": "Puntos", "bullets": ["uno", "dos"], "notes": "nota"},
        {"layout": "chart", "title": "Datos", "chart": {"kind": "bar", "categories": ["a", "b"], "series": [{"name": "s", "values": [1, 2]}]}}]}
    p = tmp_path / "a.pptx"
    render.render_pptx(spec, p)
    prs = Presentation(str(p))
    assert len(prs.slides) == 3 and any(sh.has_chart for sh in prs.slides[2].shapes)
    assert prs.slides[1].notes_slide.notes_text_frame.text == "nota"


def test_markdown_a_docspec_listas_anidadas_y_tabla_con_comas():
    s = fm.to_docspec("# T\n\n1. Uno\n   1. Uno.uno\n2. Dos\n\n| a | b |\n|---|---|\n| \"x, y\" | 2 |\n\n```py\nx=1\n```")
    tipos = [b["type"] for b in s["blocks"]]
    assert tipos == ["heading", "list", "table", "code"]
    assert s["blocks"][1]["items"][1] == {"text": "Uno.uno", "level": 1} and s["blocks"][2]["rows"][0][0] == '"x, y"'
    assert schemas.validate(s, schemas.DOC_SPEC) == []


def test_pipeline_un_reintento_con_error_exacto(tmp_path):
    vistos = []
    respuestas = iter([json.dumps({"title": "x"}), json.dumps(DOC)])

    async def modelo(msgs, opts):
        vistos.append(msgs)
        assert opts["format"] == schemas.DOC_SPEC
        return {"content": next(respuestas)}
    r = asyncio.run(generate(modelo, "haz un informe", tmp_path / "r.docx"))
    assert r["ok"] and r["intentos"] == 2 and "falta «blocks»" in vistos[1][-1]["content"]


def test_pipeline_falla_tras_dos_intentos(tmp_path):
    async def modelo(msgs, opts):
        return {"content": "no json"}
    r = asyncio.run(generate(modelo, "x", tmp_path / "r.pdf"))
    assert not r["ok"] and r["path"] is None and r["errors"]


def test_validate_detecta_pdf_vacio_y_zip_roto(tmp_path):
    (tmp_path / "roto.docx").write_bytes(b"no es zip")
    assert validate_output(tmp_path / "roto.docx") == ["no es un ZIP de Office válido"]
    assert validate_output(tmp_path / "nada.pdf") == ["el archivo no existe o está vacío"]
