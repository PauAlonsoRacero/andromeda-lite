import json
from pathlib import Path

from pypdf import PdfReader

from app.core.docgen.render import render_pdf


def test_document_retains_subscript(tmp_path):
    path = tmp_path / "jardines.pdf"
    spec = json.loads((Path(__file__).resolve().parent / "fixtures/documento_subindice.json").read_text(encoding="utf-8"))
    render_pdf(spec, path)
    text = " ".join(" ".join(p.extract_text() for p in PdfReader(path).pages).split())
    assert "CO₂" in text
    assert all(block["text"] in text for block in spec["blocks"])
