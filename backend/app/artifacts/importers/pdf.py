"""importers/pdf.py — ART2-018: pdf → «Documento» (solo texto extraíble) + informe. Sin OCR, sin ejecutar JavaScript ni abrir acciones/enlaces.

El texto con su estructura (títulos, listas, tablas) lo da `environments/pdf_ingest.py`; si no puede, se lee página a página con pypdf.
pypdf (ya en requirements) solo LEE. Cifrado → se rechaza (no se prueba ninguna contraseña). Páginas sin texto (escaneadas) se informan.
"""
from __future__ import annotations

import io
import re

from app.artifacts.importers import common as C
from app.artifacts.importers.common import ImportRejected, Report, clean_text

MAX_PAGES = 200
MAX_PDF_PAGES_HARD = 2000
MAX_CHARS = 600_000


def import_pdf(data: bytes, name: str, rep: Report) -> dict:
    if len(data) > C.MAX_FILE_BYTES:
        raise ImportRejected("too_large", f"el PDF pesa {len(data) // 1024} KiB (máximo {C.MAX_FILE_BYTES // 1024 // 1024} MiB)")
    if not data.lstrip(b"\x00\t\r\n ")[:1024].startswith(b"%PDF-") and b"%PDF-" not in data[:1024]:
        raise ImportRejected("corrupt", "no es un PDF (falta la cabecera %PDF-)")
    try:
        from pypdf import PdfReader
        from pypdf.errors import PyPdfError
    except ImportError as exc:                                  # pragma: no cover
        raise ImportRejected("unsupported", "pypdf no está disponible") from exc
    try:
        reader = PdfReader(io.BytesIO(data), strict=False)
        if reader.is_encrypted:
            raise ImportRejected("encrypted", "el PDF está cifrado; no se abre")
        n = len(reader.pages)
    except ImportRejected:
        raise
    except (PyPdfError, Exception) as exc:                      # noqa: BLE001 - un PDF dañado puede fallar de muchas maneras
        raise ImportRejected("corrupt", f"PDF no válido: {type(exc).__name__}") from exc
    if n > MAX_PDF_PAGES_HARD:
        raise ImportRejected("too_large", f"{n} páginas (máximo {MAX_PDF_PAGES_HARD})")
    root = {}
    try:
        root = reader.trailer["/Root"]
        if "/OpenAction" in root or "/AA" in root:
            rep.drop("pdf_action", "documento", "acción al abrir: se ignora")
        names = root.get("/Names")
        if names is not None and names.get_object().get("/JavaScript") is not None:
            rep.drop("javascript", "documento", "JavaScript incrustado: no se ejecuta")
        if names is not None and names.get_object().get("/EmbeddedFiles") is not None:
            rep.drop("embedded_object", "documento", "archivos adjuntos: no se importan")
        if "/AcroForm" in root:
            rep.drop("form", "documento", "formulario: no se importan los campos")
    except Exception:                                            # noqa: BLE001
        rep.warn("unreadable_catalog", "documento", "no se pudo inspeccionar el catálogo")
    take = min(n, MAX_PAGES)
    if n > take:
        rep.warn("truncated", "páginas", f"{n} páginas: se leen las {take} primeras")
    blocks: list[dict] = []
    empty, chars, links = 0, 0, 0
    for i in range(take):
        try:
            page = reader.pages[i]
            for a in (page.get("/Annots") or []):
                act = a.get_object().get("/A")
                if act is not None:
                    s = str(act.get_object().get("/S"))
                    links += 1
                    if "Launch" in s or "JavaScript" in s:
                        rep.drop("pdf_action", f"página {i + 1}", f"acción {s}: se ignora")
            txt = clean_text(page.extract_text() or "")
        except Exception:                                        # noqa: BLE001
            rep.warn("page_error", f"página {i + 1}", "no se pudo leer el texto de la página")
            txt = ""
        if len(txt.strip()) < 5:
            empty += 1
            continue
        if blocks:
            blocks.append({"type": "page_break"})
        for para in re.split(r"\n\s*\n", txt):
            para = " ".join(para.split())
            if not para:
                continue
            chars += len(para)
            if chars > MAX_CHARS or len(blocks) >= 1990:
                rep.warn("truncated", f"página {i + 1}", "límite de texto alcanzado: el resto no se importa")
                break
            blocks.append({"type": "paragraph", "text": para[:4000]})
        if chars > MAX_CHARS or len(blocks) >= 1990:
            break
    from app.environments import pdf_ingest
    rico = pdf_ingest.read(data, max_pages=take, max_chars=MAX_CHARS) if blocks else None
    if rico and len(rico["blocks"]) <= 1990:
        blocks = [{**b, **({"text": clean_text(b["text"])} if "text" in b else {})} for b in rico["blocks"]]
    if links:
        rep.drop("hyperlink", "enlaces", f"{links} enlaces/acciones: no se siguen")
    if empty:
        rep.warn("scanned_pdf", "páginas", f"{empty} de {take} páginas sin texto extraíble (posible escaneado): no se hace OCR")
    if not blocks:
        blocks = [{"type": "paragraph", "text": ""}]
    title = ""
    try:
        title = clean_text((reader.metadata or {}).get("/Title") or "", 300).strip()
    except Exception:                                            # noqa: BLE001
        pass
    rep.stats = {"pages": n, "pages_read": take, "pages_without_text": empty, "blocks": len(blocks), "engine": rico["engine"] if rico else "pypdf"}
    return {"title": title or C.safe_title(name), "blocks": blocks}
