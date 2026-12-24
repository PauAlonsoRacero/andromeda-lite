"""importers — ART2-013/018: «empezar desde un archivo real». `import_file(nombre, bytes)` → {type, title, content, report}.

Reglas: límites antes de abrir; el contenido es dato no confiable y se valida con el `Kind` de destino (se rechaza, no se «arregla»);
macros, enlaces y objetos externos se descartan con informe; nada se ejecuta ni se descarga. Sin dependencias nuevas.
"""
from __future__ import annotations

import posixpath

from app.artifacts.importers.common import ImportRejected, Report, safe_title  # noqa: F401

# extensión → (tipo de artefacto, formato)
SUPPORTED = {"csv": ("sheet", "csv"), "tsv": ("sheet", "tsv"), "xlsx": ("sheet", "xlsx"), "xlsm": ("sheet", "xlsx"),
             "docx": ("docs", "docx"), "docm": ("docs", "docx"), "pdf": ("docs", "pdf"), "pptx": ("slides", "pptx"), "pptm": ("slides", "pptx"),
             "excalidraw": ("whiteboard", "excalidraw"), "png": ("whiteboard", "excalidraw"), "svg": ("whiteboard", "excalidraw")}   # png y svg: solo si llevan la pizarra dentro


def import_file(name: str, data: bytes, title: str | None = None) -> dict:
    from app.artifacts import kinds
    from app.artifacts.importers import board, office, pdf, sheets
    ext = posixpath.basename(str(name or "").replace("\\", "/")).rsplit(".", 1)[-1].lower() if "." in str(name or "") else ""
    if ext not in SUPPORTED:
        raise ImportRejected("unsupported", f"formato «.{ext}» no admitido (admitidos: {', '.join(sorted(SUPPORTED))})")
    kind, fmt = SUPPORTED[ext]
    if not isinstance(data, (bytes, bytearray)) or not data:
        raise ImportRejected("corrupt", "archivo vacío")
    data = bytes(data)
    rep = Report(fmt)
    if ext in ("xlsm", "docm", "pptm"):
        rep.warn("macro_format", name, "formato con macros: se importa solo el contenido; las macros se descartan")
    fn = {"csv": sheets.import_csv, "tsv": sheets.import_csv, "xlsx": sheets.import_xlsx, "docx": office.import_docx,
          "pptx": office.import_pptx, "pdf": pdf.import_pdf, "excalidraw": board.import_board}[fmt]
    content = fn(data, name, rep)
    try:
        content = kinds.get(kind).validate(content)               # lo importado también pasa por la validación del tipo
    except ValueError as exc:
        raise ImportRejected("invalid", f"el contenido importado no es válido para «{kind}»: {exc}") from exc
    t = (title or "").strip() or (content.get("title") if isinstance(content, dict) and kind != "sheet" else "") or safe_title(name)
    return {"type": kind, "title": " ".join(str(t).split())[:120], "content": content, "report": rep.as_dict()}
