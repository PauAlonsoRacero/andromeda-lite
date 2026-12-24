import pytest
from app.artifacts.kinds.docs import Docs, to_html
from app.core.docgen.render import render_docx, render_pdf


def test_references(tmp_path):
    from docx import Document
    from pypdf import PdfReader
    spec = Docs().validate({"title": "Informe", "blocks": [
        {"type": "toc", "id": "b00000"},
        {"type": "heading", "id": "b00001", "text": "Sección"},
        {"type": "footnote", "id": "b00002", "source": "b00001", "text": "Referencia"},
    ]})
    html = to_html(spec)
    assert 'href="#block-1"' in html and 'href="#note-1"' in html
    assert 'id="note-1"' in html and 'id="block-1"' in html
    render_docx(spec, tmp_path / "test.docx")
    text = [p.text for p in Document(tmp_path / "test.docx").paragraphs]
    assert text.count("Sección") == 2 and "[1] Referencia" in text
    render_pdf(spec, tmp_path / "test.pdf")
    page = PdfReader(tmp_path / "test.pdf").pages[0]
    assert "Referencia" in page.extract_text()
    spec["blocks"][1]["text"] = "<img>"
    assert to_html(spec).count("&lt;img&gt;") == 2
    del spec["blocks"][1]
    assert 'href="#block-1"' not in to_html(spec)
    assert "Referencia" in to_html(spec)


def test_duplicate_toc():
    with pytest.raises(ValueError):
        Docs().validate({"title": "", "blocks": [{"type": "toc"}]*2})
