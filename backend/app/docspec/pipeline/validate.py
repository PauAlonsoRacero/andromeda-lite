"""core/docgen/validate.py — abre el resultado con su biblioteca y comprueba lo que suele salir mal (P26/P27)."""
from __future__ import annotations

import zipfile
from pathlib import Path


def validate_output(path: Path) -> list[str]:
    path = Path(path)
    ext = path.suffix.lower()
    probs: list[str] = []
    if not path.is_file() or path.stat().st_size == 0:
        return ["el archivo no existe o está vacío"]
    if ext in (".docx", ".xlsx", ".pptx"):
        try:
            with zipfile.ZipFile(path) as z:
                if z.testzip() is not None:
                    return ["ZIP dañado"]
                if any(n.lower().endswith(("vbaproject.bin",)) for n in z.namelist()):
                    probs.append("contiene macros")
        except zipfile.BadZipFile:
            return ["no es un ZIP de Office válido"]
    try:
        if ext == ".docx":
            from docx import Document
            d = Document(str(path))
            if not any(p.text.strip() for p in d.paragraphs) and not d.tables:
                probs.append("documento sin texto")
            probs += [f"párrafo de {len(p.text)} caracteres (> 2000)" for p in d.paragraphs if len(p.text) > 2000][:3]
        elif ext == ".xlsx":
            from openpyxl import load_workbook
            wb = load_workbook(str(path))
            for ws in wb.worksheets:
                if ws.max_row <= 1 and ws.max_column <= 1 and ws.cell(1, 1).value is None:
                    probs.append(f"hoja «{ws.title}» vacía")
                if ws.max_column > 50:
                    probs.append(f"hoja «{ws.title}» con {ws.max_column} columnas")
        elif ext == ".pptx":
            from pptx import Presentation
            from pptx.util import Emu
            prs = Presentation(str(path))
            for i, sl in enumerate(prs.slides, 1):
                for sh in sl.shapes:
                    if sh.has_text_frame:
                        txt = sh.text_frame.text
                        area = (Emu(sh.width).inches * Emu(sh.height).inches) if sh.width and sh.height else 0
                        if area and len(txt) / area > 60:          # ≈ caracteres por pulgada² a 18-20 pt
                            probs.append(f"diapositiva {i}: el texto probablemente desborda su caja")
        elif ext == ".pdf":
            import pypdfium2 as pdfium
            pdf = pdfium.PdfDocument(str(path))
            if len(pdf) == 0:
                probs.append("PDF sin páginas")
            texto = "".join(pdf[i].get_textpage().get_text_range() for i in range(min(len(pdf), 3)))
            if not texto.strip():
                probs.append("PDF sin texto extraíble")
    except Exception as exc:                                   # noqa: BLE001 — no abre: eso ya es el problema
        probs.append(f"no se pudo abrir: {str(exc)[:120]}")
    return probs
