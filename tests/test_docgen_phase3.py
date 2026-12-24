"""Fase 3.1–3.3: guion declarativo → archivos reales, validación accionable y verificación determinista."""
import io
import json
import shutil
import zipfile

import pytest

from app.agent.docgen import _handler as create_document
from app.agent.tools import ToolContext, ToolError
from app.core.workspace import Workspace
from app.docspec.render import render
from app.docspec.schema import SpecError, parse_number, validate
from app.docspec.verify import verify


def _ctx(tmp_path):
    return ToolContext(workspace=Workspace(tmp_path))


def _blocks():
    return [{"type": "heading", "level": 1, "text": "Año económico — niño"},
            {"type": "paragraph", "text": "Café «ñandú» cuesta 5 €. Ça va, Größe."},
            {"type": "list", "ordered": False, "items": ["a", {"text": "b", "items": ["b1", {"text": "b2", "items": ["b3"]}]}]},
            {"type": "table", "header": [f"Col{i}" for i in range(12)],
             "rows": [[f"valor largo número {i}{j}" for i in range(12)] for j in range(60)]}]


@pytest.mark.parametrize("fmt", ["docx", "pdf", "md", "html"])
def test_text_formats_open_and_keep_accents(fmt):
    spec = validate({"version": 1, "format": fmt, "title": "Informe", "blocks": _blocks()})
    data = render(spec)
    rep = verify(data, spec)
    assert rep.ok, rep.fallos
    if fmt == "docx":
        from docx import Document
        d = Document(io.BytesIO(data))
        assert any("ñandú" in p.text for p in d.paragraphs)
        assert len(d.tables[0].rows) == 61
        assert {p.style.name for p in d.paragraphs} >= {"List Bullet", "List Bullet 2", "List Bullet 3"}
    if fmt == "pdf":
        from pypdf import PdfReader
        r = PdfReader(io.BytesIO(data))
        assert len(r.pages) > 1                          # F3: paginación automática con tabla ancha y larga
        assert "ñandú" in "".join(p.extract_text() for p in r.pages)
    if fmt == "md":
        assert "ñandú" in data.decode() and "   - b1" in data.decode()


def test_xlsx_real_numbers_decimal_comma_and_text_not_evaluated():
    spec = validate({"version": 1, "format": "xlsx", "sheets": [{
        "name": "Datos", "columns": [{"name": "Concepto", "type": "text"}, {"name": "Importe", "type": "number"}, {"name": "Uds", "type": "integer"}],
        "rows": [["=1+1", "1.234,50", "3"], ["+34 600", "2,5", "4"], ["Año", "1.234", 5]],
        "formulas": [{"cell": "B5", "formula": "=SUM(B2:B4)"}]}]})
    data = render(spec)
    rep = verify(data, spec)
    assert rep.ok, rep.fallos
    import openpyxl
    ws = openpyxl.load_workbook(io.BytesIO(data))["Datos"]
    assert ws["B2"].value == 1234.5 and ws["B3"].value == 2.5 and ws["B4"].value == 1234
    assert ws["C2"].value == 3 and ws["A2"].value == "=1+1" and ws["A2"].data_type == "s"
    assert ws["A3"].value == "+34 600" and ws["B5"].value == "=SUM(B2:B4)"
    assert any("no se han calculado" in a for a in rep.asumido)


def test_xlsx_bad_number_has_actionable_error():
    spec = validate({"version": 1, "format": "xlsx", "sheets": [{"name": "H", "columns": [{"name": "n", "type": "number"}], "rows": [["abc"]]}]})
    with pytest.raises(ValueError, match="hoja «H», fila 1, columna «n»"):
        render(spec)


@pytest.mark.parametrize("f", ['=HYPERLINK("http://x")', "=WEBSERVICE(\"u\")", "='[a.xlsx]H'!A1", "=Hoja2!A1", "=EXEC(1)", "=SUM(A1:A2", "=INDIRECT(\"A1\")"])
def test_dangerous_formulas_rejected(f):
    with pytest.raises(SpecError):
        validate({"version": 1, "format": "xlsx", "sheets": [{"name": "H", "columns": [{"name": "a", "type": "text"}], "rows": [["x"]], "formulas": [{"cell": "A3", "formula": f}]}]})


def test_pptx_60_slides_limit_and_nested_bullets():
    slides = [{"title": f"Diapositiva {i} ñ", "bullets": ["a", {"text": "b", "items": ["c"]}], "notes": "nota"} for i in range(60)]
    spec = validate({"version": 1, "format": "pptx", "slides": slides})
    data = render(spec)
    assert verify(data, spec).ok
    from pptx import Presentation
    assert len(Presentation(io.BytesIO(data)).slides) == 60
    with pytest.raises(SpecError, match="1 a 60"):
        validate({"version": 1, "format": "pptx", "slides": slides + [slides[0]]})


def test_pptx_table_and_cover():
    spec = validate({"version": 1, "format": "pptx", "slides": [
        {"title": "Portada", "subtitle": "Sub", "cover": True},
        {"title": "Tabla", "table": {"header": ["a", "b"], "rows": [["1", "2"]]}}]})
    assert verify(render(spec), spec).ok


def test_validation_lists_all_problems_with_paths():
    with pytest.raises(SpecError) as e:
        validate({"version": 2, "format": "docx", "blocks": [{"type": "heading", "level": 9, "text": ""}, {"type": "zzz"},
                                                             {"type": "table", "header": ["a"], "rows": [["1", "2"]]}]})
    p = "\n".join(e.value.problems)
    assert "version" in p and "blocks[0].level" in p and "blocks[1].type" in p and "blocks[2].rows[0]" in p


def test_json_string_spec_accepted_and_invalid_json_message():
    assert validate(json.dumps({"version": 1, "format": "md", "blocks": [{"type": "paragraph", "text": "x"}]}))["format"] == "md"
    with pytest.raises(SpecError, match="JSON"):
        validate("{no")


def test_parse_number_rules():
    assert [parse_number(x) for x in ["1,5", "1.234,50", "1.234", "3.5", "12 %", "1,234,567", "x", True]] == [1.5, 1234.5, 1234, 3.5, 12, 1234567, None, None]


def test_markers_block_the_file(tmp_path):
    ctx = _ctx(tmp_path)
    spec = {"version": 1, "format": "docx", "blocks": [{"type": "paragraph", "text": "TODO: completar esto"}]}
    with pytest.raises(ToolError, match="sin completar"):
        create_document(ctx, {"path": "a.docx", "spec": spec})
    assert not (tmp_path / "outputs" / "a.docx").exists()


def test_tool_writes_to_outputs_emits_event_and_footer(tmp_path):
    ctx = _ctx(tmp_path)
    out = create_document(ctx, {"path": "informe.docx", "spec": {"version": 1, "format": "docx", "title": "T", "blocks": [{"type": "paragraph", "text": "hola"}]}})
    assert (tmp_path / "outputs" / "informe.docx").is_file()
    assert "Verificado:" in out and "Asumido:" in out
    o = ctx.extra["outputs"][0]
    assert o["path"] == "outputs/informe.docx" and len(o["sha256"]) == 64
    create_document(ctx, {"path": "docs/x.md", "spec": {"version": 1, "format": "md", "blocks": [{"type": "paragraph", "text": "y"}]}})
    assert (tmp_path / "docs" / "x.md").is_file()


def test_two_failures_then_stop_message_and_previous_version_kept(tmp_path):
    ctx = _ctx(tmp_path)
    ok = {"version": 1, "format": "md", "blocks": [{"type": "paragraph", "text": "bueno"}]}
    create_document(ctx, {"path": "n.md", "spec": ok})
    bad = {"version": 1, "format": "md", "blocks": [{"type": "paragraph", "text": "TODO"}]}
    with pytest.raises(ToolError) as e1:
        create_document(ctx, {"path": "n.md", "spec": bad})
    assert "vuelve a llamar" in str(e1.value)
    with pytest.raises(ToolError) as e2:
        create_document(ctx, {"path": "n.md", "spec": bad})
    assert "PARA" in str(e2.value)
    assert "bueno" in (tmp_path / "outputs" / "n.md").read_text()


def test_extension_must_match_format(tmp_path):
    with pytest.raises(ToolError, match=r"\.pdf"):
        create_document(_ctx(tmp_path), {"path": "a.docx", "spec": {"version": 1, "format": "pdf", "blocks": [{"type": "paragraph", "text": "x"}]}})


def test_image_only_from_project_and_real_png(tmp_path):
    ctx = _ctx(tmp_path)
    spec = {"version": 1, "format": "docx", "blocks": [{"type": "image", "path": "../../etc/passwd.png", "caption": "x"}]}
    with pytest.raises(ToolError):
        create_document(ctx, {"path": "i.docx", "spec": spec})
    (tmp_path / "falsa.png").write_bytes(b"no soy png")
    with pytest.raises(ToolError, match="PNG/JPEG"):
        create_document(ctx, {"path": "i.docx", "spec": {**spec, "blocks": [{"type": "image", "path": "falsa.png"}]}})
    from PIL import Image
    Image.new("RGB", (40, 30), "red").save(tmp_path / "ok.png")
    create_document(ctx, {"path": "i.docx", "spec": {**spec, "blocks": [{"type": "image", "path": "ok.png", "caption": "rojo"}]}})
    assert any(n.startswith("word/media/") for n in zipfile.ZipFile(tmp_path / "outputs" / "i.docx").namelist())


def test_html_has_no_scripts_and_escapes():
    spec = validate({"version": 1, "format": "html", "blocks": [{"type": "paragraph", "text": "<script>alert(1)</script>"}]})
    d = render(spec).decode()
    assert "<script>" not in d and "&lt;script&gt;" in d and "default-src 'none'" in d


@pytest.mark.skipif(not shutil.which("soffice"), reason="LibreOffice no instalado")
@pytest.mark.parametrize("fmt", ["docx", "xlsx", "pptx"])
def test_libreoffice_opens_results(fmt):
    if fmt == "docx":
        spec = {"version": 1, "format": fmt, "blocks": _blocks()}
    elif fmt == "xlsx":
        spec = {"version": 1, "format": fmt, "sheets": [{"name": "H", "columns": [{"name": "n", "type": "number"}], "rows": [["1,5"], ["2"]], "formulas": [{"cell": "A4", "formula": "=SUM(A2:A3)"}]}]}
    else:
        spec = {"version": 1, "format": fmt, "slides": [{"title": "Hola", "bullets": ["x"]}]}
    s = validate(spec)
    rep = verify(render(s), s, libreoffice=True)
    assert rep.ok, rep.fallos
    assert any("LibreOffice" in v for v in rep.verificado)


# ── 3.5 versiones, edición externa y vista previa ───────────────────────────
def _md(text):
    return {"version": 1, "format": "md", "blocks": [{"type": "paragraph", "text": text}]}


def test_regenerate_own_file_is_allowed_and_versioned(tmp_path):
    ctx = _ctx(tmp_path)
    create_document(ctx, {"path": "r.md", "spec": _md("uno")})
    create_document(ctx, {"path": "r.md", "spec": _md("dos")})
    assert "dos" in (tmp_path / "outputs" / "r.md").read_text()
    assert len(ctx.workspace.versions.history("outputs/r.md")) == 2


def test_external_edit_is_not_overwritten_without_confirmation(tmp_path):
    ctx = _ctx(tmp_path)
    create_document(ctx, {"path": "r.md", "spec": _md("uno")})
    f = tmp_path / "outputs" / "r.md"
    f.write_text("editado a mano por Pau", encoding="utf-8")
    with pytest.raises(ToolError, match="replace_external"):
        create_document(ctx, {"path": "r.md", "spec": _md("dos")})
    assert f.read_text() == "editado a mano por Pau"
    create_document(ctx, {"path": "r.md", "spec": _md("dos"), "replace_external": True})
    assert "dos" in f.read_text()
    # la edición de Pau sigue recuperable en el historial
    hs = ctx.workspace.versions.history("outputs/r.md")
    assert any(ctx.workspace.versions.get(h["before"]) == "editado a mano por Pau".encode() for h in hs if h["before"])


def test_preexisting_user_file_is_not_overwritten(tmp_path):
    ctx = _ctx(tmp_path)
    (tmp_path / "outputs").mkdir()
    (tmp_path / "outputs" / "mio.md").write_text("mío")
    with pytest.raises(ToolError, match="replace_external"):
        create_document(ctx, {"path": "mio.md", "spec": _md("x")})


def test_preview_is_escaped_approximate_and_sandboxed(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from app import create_app
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "data"))
    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(ws))
    spec = validate({"version": 1, "format": "docx", "blocks": [{"type": "paragraph", "text": "<img src=x onerror=alert(1)> hola"}]})
    (ws / "p.docx").write_bytes(render(spec))
    (ws / "a.exe").write_bytes(b"x")
    c = TestClient(create_app())
    r = c.get("/api/files/preview", params={"path": "p.docx"})
    assert r.status_code == 200 and "aproximada" in r.text
    assert "<img" not in r.text and "&lt;img" in r.text
    assert "default-src 'none'" in r.headers["content-security-policy"]
    assert c.get("/api/files/preview", params={"path": "../x.docx"}).status_code == 400
    assert c.get("/api/files/preview", params={"path": "a.exe"}).status_code == 400
