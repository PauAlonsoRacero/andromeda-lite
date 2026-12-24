import io
from pypdf import PdfReader
from app.artifacts.slide_pdf import render


def test_pdf_preserves_scientific_notation():
    spec = {"title": "Energía solar", "slides": [
        {"layout": "title", "title": "CO₂ y H₂O"},
        {"layout": "bullets", "title": "Beneficios", "bullets": ["Disminuir las emisiones de CO₂", "Superficie en m²"]},
    ]}
    pdf, report = render(spec)
    pages = PdfReader(io.BytesIO(pdf)).pages
    assert "CO₂ y H₂O" in pages[0].extract_text()
    assert "emisiones de CO₂" in pages[1].extract_text()
    assert not any("CID" in item for item in report["declared"])
