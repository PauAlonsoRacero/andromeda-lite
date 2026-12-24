"""artifact_renderer.py — un archivo de Office o PDF, como imágenes: una por página y la hoja de contactos de todas juntas.

La conversión la hace `docspec.pipeline.qa` con LibreOffice: cada una con su perfil temporal, así que dos a la vez no se bloquean. Sin LibreOffice o
sin con qué dibujar el PDF, `render` lo dice (`reason`) en vez de fallar: la revisión sigue con lo que se mide sobre el propio contenido."""
from __future__ import annotations

from pathlib import Path

DPI = 150


def pdf_images(data: bytes, *, dpi: int = 96, cap: int = 60) -> list:
    import pypdfium2 as pdfium
    pdf = pdfium.PdfDocument(data)
    try:
        return [pdf[i].render(scale=dpi / 72).to_pil().convert("RGB") for i in range(min(len(pdf), cap))]
    finally:
        pdf.close()


def render(path: Path, *, dpi: int = 96) -> dict:
    """{images, reason}: cada página de un .pptx, .docx, .xlsx o .pdf."""
    from app.docspec.pipeline import qa
    path = Path(path)
    try:
        if path.suffix.lower() == ".pdf":
            return {"images": pdf_images(path.read_bytes(), dpi=dpi), "reason": ""}
        pdf = qa.office_pdf(path)
    except ImportError:
        return {"images": [], "reason": "no_pdf_renderer"}
    return {"images": pdf_images(pdf, dpi=dpi), "reason": ""} if pdf else {"images": [], "reason": "no_office"}


def contact_sheet(images: list, cols: int = 4, *, width: int = 1600, gap: int = 14):
    """Rejilla numerada de miniaturas: de un vistazo se ve el ritmo, las repeticiones y lo que está vacío."""
    from PIL import Image, ImageDraw

    from app.environments.layers import _font
    if not images:
        raise ValueError("no hay páginas que juntar")
    cols = max(1, min(cols, len(images)))
    w = (width - gap * (cols + 1)) // cols
    minis = [im.resize((w, max(1, round(im.height * w / im.width)))) for im in images]
    filas = [minis[i:i + cols] for i in range(0, len(minis), cols)]
    altos = [max(m.height for m in f) for f in filas]
    pie = round(w * 0.075)
    hoja = Image.new("RGB", (width, sum(altos) + (gap + pie) * len(filas) + gap), "#6B7280")
    d, f = ImageDraw.Draw(hoja), _font(max(12, w * 0.06), True)
    y, n = gap, 0
    for fila, alto in zip(filas, altos, strict=True):
        for j, m in enumerate(fila):
            x, n = gap + j * (w + gap), n + 1
            hoja.paste(m, (x, y))
            d.text((x + w / 2, y + m.height + pie / 2), str(n), fill="#FFFFFF", font=f, anchor="mm")          # debajo: encima taparía el título
        y += alto + pie + gap
    return hoja


build_contact_sheet = contact_sheet
