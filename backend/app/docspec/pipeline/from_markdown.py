"""core/docgen/from_markdown.py — compatibilidad: el bloque antiguo `andromeda:write` con .docx/.pdf/.xlsx/.pptx trae
Markdown; se convierte a la especificación (cabeceras, listas anidadas/numeradas, tablas con comas entre comillas, código)
en vez de pintarlo «tal cual»."""
from __future__ import annotations

import csv
import io
import re

_H = re.compile(r"^(#{1,6})\s+(.*)$")
_LI = re.compile(r"^(\s*)([-*+]|\d+[.)])\s+(.*)$")


def _split_row(line: str) -> list[str]:
    s = line.strip().strip("|")
    if "|" in s:
        return [c.strip() for c in s.split("|")]
    return next(csv.reader(io.StringIO(s), skipinitialspace=True))


def _is_sep(line: str) -> bool:
    return bool(re.match(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$", line))


def to_docspec(md: str, title: str = "") -> dict:
    blocks: list[dict] = []
    lines = (md or "").replace("\r\n", "\n").split("\n")
    i, para = 0, []

    def flush():
        if para:
            blocks.append({"type": "paragraph", "text": " ".join(x.strip() for x in para)})
            para.clear()
    while i < len(lines):
        ln = lines[i]
        if ln.strip().startswith("```"):
            flush()
            lang = ln.strip()[3:].strip()
            j = i + 1
            code = []
            while j < len(lines) and not lines[j].strip().startswith("```"):
                code.append(lines[j])
                j += 1
            blocks.append({"type": "code", "text": "\n".join(code), **({"language": lang[:20]} if lang else {})})
            i = j + 1
            continue
        m = _H.match(ln)
        if m:
            flush()
            blocks.append({"type": "heading", "level": min(3, len(m.group(1))), "text": m.group(2).strip()})
            i += 1
            continue
        if ln.strip() in ("---", "***", "\\pagebreak"):
            flush()
            blocks.append({"type": "page_break"})
            i += 1
            continue
        if "|" in ln and i + 1 < len(lines) and _is_sep(lines[i + 1]):
            flush()
            header = _split_row(ln)
            rows, j = [], i + 2
            while j < len(lines) and "|" in lines[j] and lines[j].strip():
                rows.append(_split_row(lines[j]))
                j += 1
            blocks.append({"type": "table", "header": header, "rows": rows})
            i = j
            continue
        m = _LI.match(ln)
        if m:
            flush()
            ordered = m.group(2)[0].isdigit()
            items, j = [], i
            while j < len(lines) and (mm := _LI.match(lines[j])):
                nivel = len(mm.group(1).replace("\t", "    ")) // 2
                items.append({"text": mm.group(3).strip(), "level": min(nivel, 3)} if nivel else mm.group(3).strip())
                j += 1
            blocks.append({"type": "list", "ordered": ordered, "items": items})
            i = j
            continue
        if not ln.strip():
            flush()
        else:
            para.append(ln)
        i += 1
    flush()
    if not title:
        title = next((b["text"] for b in blocks if b["type"] == "heading"), "Documento")
    # el título solo va en los metadatos: el texto del documento es exactamente el que escribió el modelo
    return {"title": title[:300], "show_title": False, "blocks": blocks or [{"type": "paragraph", "text": ""}]}


def to_sheetspec(md: str) -> dict:
    """Tabla Markdown o CSV → una hoja."""
    lines = [x for x in (md or "").splitlines() if x.strip()]
    filas = [_split_row(x) for x in lines if not _is_sep(x)]
    if not filas:
        filas = [[""]]
    return {"sheets": [{"name": "Hoja1", "header": filas[0], "rows": filas[1:], "freeze_header": True}]}
