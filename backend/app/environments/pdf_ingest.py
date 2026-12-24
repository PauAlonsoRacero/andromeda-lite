"""pdf_ingest.py — de un PDF a bloques de documento con su estructura: títulos, párrafos, listas y tablas en orden de lectura.

Con Docling instalado se usa Docling (sin red: solo con sus modelos ya descargados). Si no, pdfplumber: los títulos salen del tamaño de letra,
las tablas de sus líneas y las columnas del hueco central. Devuelve None cuando no hay con qué, y quien llama lee el texto a secas. El contenido
es DATO no fiable: aquí no se interpreta nada."""
from __future__ import annotations

import io
import logging
import os
import re
import statistics
import tempfile
from pathlib import Path

log = logging.getLogger("andromeda.pdf_ingest")
_BULLET = re.compile(r"^[•◦▪‣·●–-]\s+")
_NUM = re.compile(r"^\d{1,2}[.)]\s+")


def read(data: bytes, *, max_pages: int = 200, max_chars: int = 600_000) -> dict | None:
    for name, fn in (("docling", _docling), ("pdfplumber", _plumber)):
        try:
            blocks = fn(data, max_pages, max_chars)
        except ImportError:
            continue
        except Exception as exc:                                      # noqa: BLE001 — un PDF raro no puede tumbar la importación: queda pypdf
            log.info("%s no pudo leer el PDF: %s", name, type(exc).__name__)
            continue
        if blocks:
            return {"blocks": blocks, "engine": name}
    return None


def _docling(data: bytes, max_pages: int, max_chars: int) -> list[dict]:
    from docling.document_converter import DocumentConverter

    from app.docspec.pipeline.from_markdown import to_docspec
    antes = {k: os.environ.get(k) for k in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE")}
    os.environ.update(dict.fromkeys(antes, "1"))                       # sus modelos o están o no están: nunca se descargan desde aquí
    try:
        with tempfile.TemporaryDirectory(prefix="andromeda-pdf-") as d:
            f = Path(d) / "documento.pdf"
            f.write_bytes(data)
            md = DocumentConverter().convert(f, max_num_pages=max_pages).document.export_to_markdown()
    finally:
        for k, v in antes.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
    return to_docspec(md[:max_chars], "Documento")["blocks"]


def _lines(words: list[dict]) -> list[dict]:
    out: list[dict] = []
    for w in sorted(words, key=lambda w: (round(w["top"] / 3), w["x0"])):
        u = out[-1] if out else None
        if u and abs(u["top"] - w["top"]) < 3 and w["x0"] - u["x1"] < 40:
            u["text"] += " " + w["text"]
            u["x1"], u["bottom"], u["size"] = max(u["x1"], w["x1"]), max(u["bottom"], w["bottom"]), max(u["size"], w["size"])
            u["bold"] = u["bold"] and w["bold"]
        else:
            out.append({k: w[k] for k in ("text", "x0", "x1", "top", "bottom", "size", "bold")})
    return out


def _columns(words: list[dict], width: float) -> list[list[dict]]:
    """Dos columnas si hay un pasillo vacío en el centro que casi nada cruza; lo que lo cruza (un título) va primero."""
    m = width / 2
    cruza = [w for w in words if w["x0"] < m - 6 and w["x1"] > m + 6]
    izq, der = [w for w in words if w["x1"] <= m + 6 and w not in cruza], [w for w in words if w["x0"] >= m - 6 and w not in cruza]
    pasillo = sum(m - 9 < w["x1"] <= m + 6 or m - 6 <= w["x0"] < m + 6 for w in izq + der)
    if len(izq) > 40 and len(der) > 40 and len(cruza) <= 0.06 * len(words) and pasillo < 0.05 * len(words):
        fin = max((w["bottom"] for w in cruza if w["top"] < min(x["top"] for x in izq + der) + 1), default=0)
        cab = [w for w in words if w["bottom"] <= fin + 1]
        return [c for c in (cab, [w for w in izq + cruza if w not in cab], [w for w in der if w not in cab]) if c]
    return [words]


def _plumber(data: bytes, max_pages: int, max_chars: int) -> list[dict]:
    import pdfplumber
    paginas = []
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        for pg in pdf.pages[:max_pages]:
            tabs = [t for t in pg.find_tables() if len(t.rows) > 1 and any(len(r.cells) > 1 for r in t.rows)]
            ws = pg.extract_words(extra_attrs=["size", "fontname"], keep_blank_chars=False)
            for w in ws:
                w["bold"] = bool(re.search(r"bold|black|heavy|semibold", w.pop("fontname", "") or "", re.I))
            fuera = [w for w in ws if not any(t.bbox[0] - 1 <= (w["x0"] + w["x1"]) / 2 <= t.bbox[2] + 1 and t.bbox[1] - 1 <= (w["top"] + w["bottom"]) / 2 <= t.bbox[3] + 1 for t in tabs)]
            paginas.append((pg.width, pg.height, fuera, [(t.bbox[1], [[" ".join((c or "").split()) for c in r] for r in t.extract()]) for t in tabs]))
    tam = [round(w["size"], 1) for _, _, ws, _ in paginas for w in ws for _ in w["text"]]
    if not tam:
        return []
    cuerpo = statistics.mode(tam)
    grandes = sorted({round(s) for s in tam if s > cuerpo * 1.12}, reverse=True)[:3]
    # cabeceras y pies que se repiten en casi todas las páginas
    borde: dict[str, int] = {}
    clave = lambda t: re.sub(r"\d+", "#", t)                                       # noqa: E731
    for _, h, ws, _ in paginas:
        for t in {clave(ln["text"]) for ln in _lines(ws) if ln["top"] < h * 0.07 or ln["bottom"] > h * 0.93}:
            borde[t] = borde.get(t, 0) + 1
    out: list[dict] = []
    total = 0
    for _ancho, _alto, ws, tabs in paginas:
        elems: list[tuple[float, dict]] = []
        cols = _columns(ws, _ancho)
        for n, col in enumerate(cols):
            prev = None
            for ln in _lines(col):
                if (ln["top"] < _alto * 0.07 or ln["bottom"] > _alto * 0.93) and (borde.get(clave(ln["text"]), 0) > max(1, len(paginas) * 0.6) or re.fullmatch(r"\W*\d+\W*", ln["text"])):
                    continue
                txt, y = ln["text"].strip(), n * 1e5 + ln["top"]
                nivel = next((i for i, g in enumerate(grandes, 1) if round(ln["size"]) >= g), 0) if len(txt) < 160 else 0
                if nivel:
                    b = {"type": "heading", "level": nivel, "text": txt}
                elif _BULLET.match(txt) or _NUM.match(txt):
                    b = {"type": "list", "ordered": bool(_NUM.match(txt)), "items": [_NUM.sub("", _BULLET.sub("", txt))]}
                else:
                    b = {"type": "paragraph", "text": txt}
                u = elems[-1][1] if elems else None
                junto = prev is not None and ln["top"] - prev["bottom"] < (ln["bottom"] - ln["top"]) * 0.75
                if u and junto and b["type"] == "paragraph" and u["type"] in ("paragraph", "list") and (u["type"] == "paragraph" or ln["x0"] > prev["x0"] - 2):
                    if u["type"] == "paragraph":
                        u["text"] = _glue(u["text"], txt)
                    else:
                        u["items"][-1] = _glue(u["items"][-1], txt)
                elif u and b["type"] == "list" and u["type"] == "list" and u["ordered"] == b["ordered"]:
                    u["items"] += b["items"]
                elif u and junto and b["type"] == "heading" and u["type"] == "heading" and u["level"] == nivel:
                    u["text"] = _glue(u["text"], txt)
                else:
                    elems.append((y, b))
                prev = ln
                total += len(txt)
        for y, filas in tabs:
            filas = [f for f in filas if any(f)]
            if filas:
                elems.append((y, {"type": "table", "header": filas[0], "rows": filas[1:]}))
        elems.sort(key=lambda e: e[0])
        if out and elems and out[-1]["type"] == elems[0][1]["type"] == "paragraph" and not re.search(r"[.:;!?»”\"]$", out[-1]["text"]):
            out[-1]["text"] = _glue(out[-1]["text"], elems.pop(0)[1]["text"])       # un párrafo partido por el salto de página
        out += [b for _, b in elems]
        if total > max_chars:
            break
    return [{**b, "text": b["text"][:4000]} if "text" in b else b for b in out]


def _glue(a: str, b: str) -> str:
    """Une dos líneas; deshace el guion de corte solo entre minúsculas."""
    return a[:-1] + b if re.search(r"[^\W\d_]-$", a) and b[:1].islower() else a + " " + b
