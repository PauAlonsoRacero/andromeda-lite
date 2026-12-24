import pytest
from app.artifacts.kinds.docs import Docs, to_html
from app.core.docgen.render import render_docx, render_pdf


def test_families(tmp_path):
    from docx import Document
    from pypdf import PdfReader
    old = Docs().validate(Docs.templates["informe"])
    assert "font-family" not in to_html(old)
    spec = Docs().validate(dict(old, font_body="Georgia", font_headings="Menlo"))
    assert "font-family:Georgia,serif" in to_html(spec)
    assert "font-family:Menlo,monospace" in to_html(spec)
    render_docx(spec, tmp_path / "test.docx")
    doc = Document(tmp_path / "test.docx")
    assert doc.styles["Normal"].font.name == "Georgia"
    assert doc.styles["Heading 1"].font.name == "Menlo"
    render_pdf(spec, tmp_path / "test.pdf")
    page = PdfReader(tmp_path / "test.pdf").pages[0]
    names = {v.get_object()["/BaseFont"] for v in page["/Resources"]["/Font"].values()}
    assert {"/Times-Roman", "/Courier-Bold"} <= names
    assert "Resumen" in page.extract_text()


@pytest.mark.parametrize("key", ["font_headings", "font_body"])
def test_font_validation(key):
    bad = dict(Docs.templates["blank"], **{key: "</style>"})
    with pytest.raises(ValueError):
        Docs().validate(bad)
    assert "</style></style>" not in to_html(bad)
