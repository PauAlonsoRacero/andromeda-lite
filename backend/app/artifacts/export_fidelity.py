"""export_fidelity.py — ART2-003: verificación de una exportación POR CONTENIDO y canal de avisos hacia quien la pide.

`finish()` reabre el archivo generado, extrae su texto (sin dependencias nuevas: lxml, python-docx, python-pptx, openpyxl, pypdf ya van de serie)
y comprueba que cada texto del contenido de origen está, salvo lo que el formato no puede llevar y se DECLARA. Un texto que falta sin declarar
es un `ExportError`, nunca un archivo «bueno» con pérdida silenciosa. El resultado (huella, avisos, pérdidas declaradas) se deja en `LAST` para
que la ruta lo ponga en cabeceras (`X-Export-Warnings`, `X-Export-Fingerprint`) o en el manifiesto.
"""
from __future__ import annotations

import contextvars
import io
import json
import re

from app.artifacts import export_map
from app.artifacts.kinds import ExportError

_CJK = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")
_CJK_ANY = re.compile(r"[\u2e80-\u9fff\uac00-\ud7af\uf900-\ufaff\uff00-\uffef]")
LAST: contextvars.ContextVar[dict | None] = contextvars.ContextVar("andromeda_export_report", default=None)


def take_report() -> dict | None:
    """Informe de la última exportación de este contexto (y lo limpia)."""
    r = LAST.get()
    LAST.set(None)
    return r


def header_value(report: dict | None, limit: int = 600) -> str:
    """Avisos en una sola línea ASCII para una cabecera HTTP."""
    if not report:
        return ""
    txt = " | ".join(report.get("warnings", []) + report.get("declared", []))
    return txt.encode("ascii", "replace").decode("ascii").replace("\r", " ").replace("\n", " ")[:limit]


# ── extractores ───────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
def extract_text(fmt: str, data: bytes, tail: tuple[str, ...] = ()) -> str:
    if fmt == "csv":                                   # celdas ya sin el entrecomillado CSV (una cita «"» se duplica en el archivo: «""»)
        import csv
        return "\n".join(c for row in csv.reader(io.StringIO(data.decode("utf-8", "replace"))) for c in row)
    if fmt in ("md", "json", "txt"):
        return data.decode("utf-8", "replace")
    if fmt in ("html", "htm"):
        from lxml import html as lh
        return lh.fromstring(data).text_content()
    if fmt == "svg":
        from lxml import etree
        root = etree.fromstring(data, etree.XMLParser(resolve_entities=False, no_network=True))
        return " ".join(root.itertext())
    if fmt == "docx":
        from docx import Document
        d = Document(io.BytesIO(data))
        parts = [p.text for p in d.paragraphs]
        for t in d.tables:
            for row in t.rows:
                parts += [c.text for c in row.cells]
        from app.environments import office_chart
        for p in d.part.package.iter_parts():                                   # los textos de un gráfico viven en su propio XML
            if office_chart.CHART_PART.match(str(p.partname)[1:]):
                g = office_chart.cache(p.blob)
                parts += [*g["categories"], *(s["name"] for s in g["series"])]
        return "\n".join(parts)
    if fmt == "pptx":
        from pptx import Presentation
        parts: list[str] = []
        for sl in Presentation(io.BytesIO(data)).slides:
            for sh in sl.shapes:
                if sh.has_text_frame:
                    parts.append(sh.text_frame.text)
                if getattr(sh, "has_table", False) and sh.has_table:
                    parts += [c.text for r in sh.table.rows for c in r.cells]
                if getattr(sh, "has_chart", False) and sh.has_chart:
                    ch = sh.chart
                    parts += [str(c) for c in ch.plots[0].categories] + [str(s.name) for s in ch.series]
            if sl.has_notes_slide:
                parts.append(sl.notes_slide.notes_text_frame.text)
        return "\n".join(parts)
    if fmt == "xlsx":
        from openpyxl import load_workbook
        parts = []
        for ws in load_workbook(io.BytesIO(data)).worksheets:
            for row in ws.iter_rows(values_only=True):
                parts += [str(v) for v in row if v is not None]
        return "\n".join(parts)
    if fmt == "pdf":
        from pypdf import PdfReader
        cola: list[str] = []
        paginas = [_pdf_page_text(i, p.extract_text() or "", tail, cola) for i, p in enumerate(PdfReader(io.BytesIO(data)).pages, 1)]
        return "\n".join(paginas + cola)
    return ""


def _pdf_page_text(n: int, txt: str, tail: tuple[str, ...] = (), tail_out: list[str] | None = None) -> str:
    """Texto de la página n SIN su número de pie (docgen.render_pdf lo dibuja abajo a la derecha). Si un párrafo cruza el salto de página, el
    número queda en medio del párrafo y rompe la comparación por contenido. Solo se quita la primera/última línea que sea EXACTAMENTE el nº de página."""
    lines = txt.rstrip().split("\n")
    if lines and lines[0].strip() == str(n):          # reportlab dibuja el pie antes que el cuerpo: pypdf lo devuelve PRIMERO
        lines = lines[1:]
    elif lines and lines[-1].strip() == str(n):       # otros generadores lo dejan al final
        lines = lines[:-1]
    # El pie con el título y las notas también caen en medio de un párrafo que cruza la página: pasan al final (no se pierden).
    pies, cola, k = {export_map.norm(t) for t in tail if t}, [], len(lines) - 1
    while pies and k >= 0 and len(lines) - k <= 40:
        junto = re.sub(r"^\d{1,3}|\d{1,3}$", "", export_map.norm("".join(lines[k:])))
        if junto in pies or export_map.norm("".join(lines[k:])) in pies:
            cola = lines[k:] + cola
            lines = lines[:k]
        k -= 1
    if tail_out is not None:
        tail_out.extend(cola)
    return "\n".join(lines)


def missing_texts(texts: list[str], got: str, limit: int = 8) -> list[str]:
    """Textos de origen que NO están en `got` (comparación normalizada)."""
    hay = export_map.norm(got).casefold()

    def esta(t: str) -> bool:                              # «Idea: explicación» se compone como la idea en negrita y la explicación debajo: valen las dos mitades
        if export_map.norm(t).casefold() in hay:
            return True
        a, _, b = str(t).partition(": ")
        return bool(b) and len(a) <= 48 and export_map.norm(a).casefold() in hay and export_map.norm(b).casefold() in hay
    out = [t for t in texts if not esta(t)]
    return out[:limit] if limit else out


def _sheet_cells(fmt: str, data: bytes) -> int:
    if fmt == "xlsx":
        from openpyxl import load_workbook
        return sum(1 for ws in load_workbook(io.BytesIO(data)).worksheets for r in ws.iter_rows(values_only=True) for v in r if v not in (None, ""))
    import csv
    return sum(1 for r in csv.reader(io.StringIO(data.decode("utf-8", "replace"))) for v in r if v != "")


def finish(kind: str, content: dict, fmt: str, data: bytes, *, warnings: list[str] | None = None, declared: list[str] | None = None,
           extra_texts: list[str] | None = None, check_text: bool = True, tail: tuple[str, ...] = ()) -> dict:
    """Verifica `data` contra `content`, deja el informe en `LAST` y lo devuelve. Falla con ExportError si falta texto sin declarar."""
    texts, decl = export_map.expected(kind, content, fmt)
    texts = texts + list(extra_texts or [])
    declared_all = list(dict.fromkeys(list(declared or []) + decl))
    problems: list[str] = []
    if check_text and fmt == "pdf" and _CJK.search(" ".join(texts)):
        declared_all.append("texto chino/japonés/coreano: fuente CID sin extracción de texto, ese contenido no se verifica por texto")
        texts = [t for t in texts if not _CJK_ANY.search(t)]                       # el resto del documento sí se comprueba
    if check_text and fmt == "pdf":                                                # los emojis en color no tienen glifo: se omiten y se avisan
        from app.docspec.pipeline.render import solo_dibujable
        texts = [t for t in map(solo_dibujable, texts) if export_map.norm(t)]
    if check_text and fmt not in ("png", "zip"):
        try:
            got = extract_text(fmt, data, tail)
        except Exception as exc:                                                    # noqa: BLE001
            raise ExportError(f"no se pudo reabrir el {fmt.upper()} para verificarlo: {type(exc).__name__}") from exc
        miss = missing_texts(texts, got)
        if miss:
            problems.append("faltan en el " + fmt.upper() + ": " + "; ".join(repr(m[:50]) for m in miss[:3]) + (f" (+{len(miss) - 3} más)" if len(miss) > 3 else ""))
    if kind == "sheet" and fmt in ("xlsx", "csv"):
        want, got_n = export_map.sheet_cells(content, fmt), _sheet_cells(fmt, data)
        if got_n < want:
            problems.append(f"el {fmt.upper()} tiene {got_n} celdas con valor y debía tener {want}")
    if problems:
        raise ExportError("exportación con pérdida no declarada: " + " · ".join(problems))
    rep = {"format": fmt, "kind": kind, "verified": True, "fingerprint": export_map.fingerprint(kind, content),
           "warnings": list(warnings or []), "declared": declared_all, "checked_texts": len(texts), "size": len(data)}
    LAST.set(rep)
    return rep


def report_json(rep: dict) -> str:
    return json.dumps(rep, ensure_ascii=False, sort_keys=True)
