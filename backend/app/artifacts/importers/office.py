"""importers/office.py — ART2-018: docx/pptx → contenido de «Documento»/«Presentación» (DocSpec/SlideSpec) + informe.

El archivo se inspecciona antes (límites, XXE, macros, enlaces externos, plantillas remotas: ver common.scan_ooxml). El texto entra como
DATO: se limpia de controles y se guarda en bloques; no se interpreta ni se ejecuta. Lo que no cabe en el esquema (imágenes, formato en
línea, cuadros de texto, cambios con control, notas al pie, encabezados…) se descarta con informe.
"""
from __future__ import annotations

import posixpath
import re

from app.artifacts.importers import common as C
from app.artifacts.importers.common import ImportRejected, Report, clean_text

_NS = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main", "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
       "p": "http://schemas.openxmlformats.org/presentationml/2006/main", "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships"}
W = "{%s}" % _NS["w"]
A = "{%s}" % _NS["a"]
P = "{%s}" % _NS["p"]
RN = "{%s}" % _NS["r"]
MAX_BLOCKS = 2000
MAX_TEXT = 4000


def _wtext(el) -> str:
    out = []
    for n in el.iter():
        if n.tag == W + "t":
            out.append(n.text or "")
        elif n.tag in (W + "tab",):
            out.append("\t")
        elif n.tag in (W + "br", W + "cr"):
            out.append("\n")
    return "".join(out)


def _level(style: str) -> int | None:
    s = style.casefold()
    if s == "title":
        return 1
    m = re.match(r"^(heading|título|titulo|encabezado)\s*(\d)", s)
    return min(int(m.group(2)), 3) if m else None


def import_docx(data: bytes, name: str, rep: Report) -> dict:
    zf = C.open_zip(data)
    C.scan_ooxml(zf, rep)
    if "word/document.xml" not in zf.namelist():
        raise ImportRejected("corrupt", "no es un documento de Word (falta word/document.xml)")
    root = C.parse_xml(C.read_part(zf, "word/document.xml"), "word/document.xml")
    xml = C.read_part(zf, "word/document.xml")
    for tag, code, det in ((b"<w:ins ", "tracked_changes", "cambios con control: se importa el texto vigente"), (b"<w:del ", "tracked_changes", ""),
                           (b"w:txbxContent", "textbox", "cuadros de texto: no se importan"), (b"<w:footnoteReference", "footnote", "notas al pie: no se importan"),
                           (b"<w:commentReference", "comment", "comentarios: no se importan"), (b"<w:drawing", "image", "imágenes/dibujos: no se importan"),
                           (b"<w:pict", "image", "imágenes/dibujos: no se importan"), (b"<w:fldChar", "field", "campos (índices, referencias): se importa el texto visible"),
                           (b"<w:hyperlink", "hyperlink", "enlaces: se conserva el texto, no el destino")):
        if tag in xml:
            (rep.warn if code in ("tracked_changes", "field", "hyperlink") else rep.drop)(code, "word/document.xml", det)
    for n in zf.namelist():
        if re.match(r"word/(header|footer)\d*\.xml$", n):
            rep.warn("header_footer", n, "encabezados y pies: no se importan")
    body = root.find(W + "body")
    if body is None:
        raise ImportRejected("corrupt", "documento sin cuerpo")
    # estilos: id → nombre
    styles = {}
    if "word/styles.xml" in zf.namelist():
        for s in C.parse_xml(C.read_part(zf, "word/styles.xml"), "word/styles.xml").iter(W + "style"):
            nm = s.find(W + "name")
            styles[s.get(W + "styleId")] = (nm.get(W + "val") if nm is not None else "") or ""
    blocks: list[dict] = []
    pending: dict | None = None
    truncated = 0
    title = ""

    def push(b):
        nonlocal truncated
        if len(blocks) >= MAX_BLOCKS:
            truncated += 1
        else:
            blocks.append(b)

    def flush():
        nonlocal pending
        if pending:
            push(pending)
            pending = None

    for el in body:
        if el.tag == W + "p":
            ppr = el.find(W + "pPr")
            sid = ppr.find(W + "pStyle").get(W + "val") if ppr is not None and ppr.find(W + "pStyle") is not None else ""
            sname = styles.get(sid, sid or "")
            txt = clean_text(_wtext(el))
            is_list = (ppr is not None and ppr.find(W + "numPr") is not None) or sname.casefold().startswith(("list", "lista"))
            lvl = _level(sname)
            if not txt.strip():
                flush()
                continue
            if len(txt) > MAX_TEXT:
                rep.warn("truncated", "párrafo", f"párrafo de {len(txt)} caracteres recortado a {MAX_TEXT}")
                txt = txt[:MAX_TEXT]
            if lvl:
                flush()
                if not title and sname.casefold() == "title":
                    title = txt[:300]
                push({"type": "heading", "level": lvl, "text": txt[:MAX_TEXT]})
            elif is_list:
                ordered = "number" in sname.casefold() or "numer" in sname.casefold()
                if pending is None or pending["ordered"] != ordered or len(pending["items"]) >= 200:
                    flush()
                    pending = {"type": "list", "ordered": ordered, "items": []}
                pending["items"].append(txt[:2000])
            elif sname.casefold() in ("code", "source code", "código", "html preformatted", "plain text"):
                flush()
                push({"type": "code", "text": txt})
            else:
                flush()
                push({"type": "paragraph", "text": txt})
        elif el.tag == W + "tbl":
            flush()
            rows = []
            for tr in el.findall(W + "tr"):
                rows.append([clean_text(_wtext(tc), 2000).strip() for tc in tr.findall(W + "tc")][:30])
            if el.find(".//" + W + "tbl") is not None:
                rep.drop("nested_table", "tabla", "tablas anidadas: se importa el texto aplanado")
            if rows:
                if any(len(r) > 30 for r in rows) or len(rows) > 2001:
                    rep.warn("truncated", "tabla", "tabla recortada a 30 columnas y 2000 filas")
                width = max(len(r) for r in rows)
                rows = [r + [""] * (width - len(r)) for r in rows[:2001]]
                push({"type": "table", "header": rows[0], "rows": rows[1:]})
        elif el.tag in (W + "sdt",):
            rep.warn("content_control", "sdt", "controles de contenido: se ignoran")
    flush()
    if truncated:
        rep.warn("truncated", "bloques", f"{truncated} bloques descartados (máximo {MAX_BLOCKS})")
    if not blocks:
        blocks = [{"type": "paragraph", "text": ""}]
    rep.stats = {"blocks": len(blocks), "headings": sum(b["type"] == "heading" for b in blocks), "tables": sum(b["type"] == "table" for b in blocks)}
    return {"title": title or C.safe_title(name), "blocks": blocks}


# ───────────────────────────── pptx ─────────────────────────────
def _atext(p) -> str:
    out = []
    for n in p.iter():
        if n.tag == A + "t":
            out.append(n.text or "")
        elif n.tag == A + "br":
            out.append(" ")
    return "".join(out)


def _rels(zf, part: str) -> dict:
    rp = posixpath.join(posixpath.dirname(part), "_rels", posixpath.basename(part) + ".rels")
    if rp not in zf.namelist():
        return {}
    out = {}
    for r in C.parse_xml(C.read_part(zf, rp), rp):
        if (r.get("TargetMode") or "").casefold() != "external":
            out[r.get("Id")] = (r.get("Type") or "", posixpath.normpath(posixpath.join(posixpath.dirname(part), r.get("Target") or "")))
    return out


def _shapes(el):
    for ch in el:
        if ch.tag == P + "grpSp":
            yield from _shapes(ch)
        elif ch.tag in (P + "sp", P + "graphicFrame", P + "pic"):
            yield ch


def import_pptx(data: bytes, name: str, rep: Report) -> dict:
    zf = C.open_zip(data)
    C.scan_ooxml(zf, rep)
    names = set(zf.namelist())
    if "ppt/presentation.xml" not in names:
        raise ImportRejected("corrupt", "no es una presentación (falta ppt/presentation.xml)")
    pres = C.parse_xml(C.read_part(zf, "ppt/presentation.xml"), "ppt/presentation.xml")
    rels = _rels(zf, "ppt/presentation.xml")
    order = []
    for sid in pres.iter(P + "sldId"):
        t = rels.get(sid.get(RN + "id"))
        if t and t[1] in names:
            order.append(t[1])
    if not order:
        order = sorted((n for n in names if re.match(r"ppt/slides/slide\d+\.xml$", n)), key=lambda n: int(re.findall(r"\d+", n)[-1]))
    if len(order) > 60:
        rep.warn("truncated", "diapositivas", f"{len(order)} diapositivas: se importan 60")
        order = order[:60]
    slides = []
    for idx, part in enumerate(order):
        root = C.parse_xml(C.read_part(zf, part), part)
        title = sub = ""
        body: list[str] = []
        table = None
        for sh in _shapes(root.find(".//" + P + "spTree")):
            if sh.tag == P + "pic":
                rep.drop("image", f"diapositiva {idx + 1}", "imágenes: no se importan")
            elif sh.tag == P + "graphicFrame":
                tbl = sh.find(".//" + A + "tbl")
                if tbl is not None and table is None:
                    rows = [[clean_text(_atext(tc), 80).strip() for tc in tr.findall(A + "tc")][:8] for tr in tbl.findall(A + "tr")][:13]
                    if rows:
                        w = max(len(r) for r in rows)
                        rows = [r + [""] * (w - len(r)) for r in rows]
                        table = {"header": rows[0], "rows": rows[1:]}
                        if len(tbl.findall(A + "tr")) > 13 or len(tbl.findall(A + "tr")[0].findall(A + "tc")) > 8:
                            rep.warn("truncated", f"diapositiva {idx + 1}", "tabla recortada a 8 columnas y 12 filas")
                else:
                    rep.drop("chart", f"diapositiva {idx + 1}", "gráficos/objetos: no se importan")
            else:
                ph = sh.find(".//" + P + "ph")
                kind = ph.get("type") if ph is not None else ""
                paras = [clean_text(_atext(p)).strip() for p in sh.iter(A + "p")]
                paras = [p for p in paras if p]
                if kind in ("title", "ctrTitle"):
                    title = " ".join(paras)
                elif kind == "subTitle":
                    sub = " ".join(paras)
                elif kind in ("sldNum", "dt", "ftr"):
                    continue
                else:
                    body += paras
        notes = ""
        for typ, tgt in _rels(zf, part).values():
            if typ.endswith("/notesSlide") and tgt in names:
                nroot = C.parse_xml(C.read_part(zf, tgt), tgt)
                for sh in nroot.iter(P + "sp"):
                    ph = sh.find(".//" + P + "ph")
                    if ph is not None and ph.get("type") == "body":
                        notes = " ".join(clean_text(_atext(p)).strip() for p in sh.iter(A + "p")).strip()
        if len(title) > 120 or sub and len(sub) > 200 or len(body) > 8 or any(len(b) > 160 for b in body) or len(notes) > 2000:
            rep.warn("truncated", f"diapositiva {idx + 1}", "texto recortado a los límites de una diapositiva (título 120, viñetas 8×160, notas 2000)")
        s = {"layout": "title" if (idx == 0 and sub) else "table" if table else "bullets", "title": (title or f"Diapositiva {idx + 1}")[:120]}
        if sub:
            s["subtitle"] = sub[:200]
        if body and not table:
            s["bullets"] = [b[:160] for b in body[:8]]
        elif body:
            rep.warn("truncated", f"diapositiva {idx + 1}", "con tabla se descarta el texto de viñetas")
        if table:
            s["table"] = table
        if notes:
            s["notes"] = notes[:2000]
        slides.append(s)
    if not slides:
        raise ImportRejected("corrupt", "la presentación no tiene diapositivas")
    rep.stats = {"slides": len(slides)}
    return {"title": C.safe_title(name)[:200], "slides": slides}
