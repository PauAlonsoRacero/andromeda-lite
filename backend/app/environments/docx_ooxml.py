"""docx_ooxml.py — control de cambios de verdad en Word (`w:ins`, `w:del`) y comprobación del paquete.

`redline(antes, después)` compara dos DOCX hechos por Andromeda y devuelve el nuevo con las diferencias marcadas palabra a palabra: en Word se
aceptan o se rechazan una a una. Rechazarlas todas da el texto de antes; aceptarlas, el nuevo (`accept` y `reject` lo comprueban en las pruebas)."""
from __future__ import annotations

import copy
import difflib
import io
import re
import zipfile

from lxml import etree

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
q = lambda t: f"{{{W}}}{t}"                                        # noqa: E731
_WORDS = re.compile(r"\s+|\w+|[^\w\s]")


class _Marks:
    def __init__(self, author: str, date: str, start: int = 9000):
        self.author, self.date, self.n = author, date, start

    def tag(self, kind: str):
        self.n += 1
        e = etree.Element(q(kind))
        e.set(q("id"), str(self.n))
        e.set(q("author"), self.author)
        e.set(q("date"), self.date)
        return e


def _text(el) -> str:
    return "".join(t.text or "" for t in el.iter(q("t"), q("delText")))


def _has_object(el) -> bool:
    return any(True for _ in el.iter(q("drawing"), q("pict"), q("fldChar")))


def _pieces(p) -> list[tuple[str, bytes, object]]:
    """Un párrafo como lista de trozos (palabra, formato, run); un salto o un dibujo es un trozo entero."""
    out = []
    for r in p.iter(q("r")):
        rpr = r.find(q("rPr"))
        fmt = etree.tostring(rpr) if rpr is not None else b""
        txt = "".join(t.text or "" for t in r.findall(q("t")))
        if not txt or any(c.tag not in (q("rPr"), q("t")) for c in r):
            out.append(("\u0000" + (txt or etree.tostring(r).decode()), fmt, r))
            continue
        for w in _WORDS.findall(txt):
            n = etree.Element(q("r"))
            if rpr is not None:
                n.append(copy.deepcopy(rpr))
            t = etree.SubElement(n, q("t"))
            t.text = w
            t.set(XML_SPACE, "preserve")
            out.append((w, fmt, n))
    return out


def _join(runs: list) -> list:
    """Une trozos seguidos con el mismo formato."""
    out = []
    for r in runs:
        r = copy.deepcopy(r)
        a, b = (x.find(q("rPr")) for x in ((out[-1] if out else r), r))
        ta, tb = (x.findall(q("t")) for x in ((out[-1] if out else r), r))
        if out and len(ta) == len(tb) == 1 and len(r) - (b is not None) == 1 and len(out[-1]) - (a is not None) == 1 and (etree.tostring(a) if a is not None else b"") == (etree.tostring(b) if b is not None else b""):
            ta[0].text += tb[0].text
            ta[0].set(XML_SPACE, "preserve")
        else:
            out.append(r)
    return out


def _as_deleted(runs: list) -> list:
    out = []
    for r in _join(runs):
        for t in r.findall(q("t")):
            t.tag = q("delText")
            t.set(XML_SPACE, "preserve")
        if not _has_object(r):
            out.append(r)
    return out


def _mark_paragraph(p, kind: str, m: _Marks):
    """Párrafo entero añadido o borrado: su texto y también su marca de fin."""
    p = copy.deepcopy(p)
    runs = [r for _, _, r in _pieces(p)]
    ppr = p.find(q("pPr"))
    for c in list(p):
        if c is not ppr:
            p.remove(c)
    if ppr is None:
        ppr = etree.Element(q("pPr"))
        p.insert(0, ppr)
    rpr = ppr.find(q("rPr"))
    if rpr is None:
        rpr = etree.Element(q("rPr"))
        fin = next((i for i, c in enumerate(ppr) if c.tag in (q("sectPr"), q("pPrChange"))), len(ppr))
        ppr.insert(fin, rpr)
    rpr.insert(0, m.tag(kind))
    dentro = _join(runs) if kind == "ins" else _as_deleted(runs)
    if dentro:
        c = m.tag(kind)
        c.extend(dentro)
        p.append(c)
    return p


def _diff_paragraph(old, new, m: _Marks):
    a, b = _pieces(old), _pieces(new)
    p = copy.deepcopy(new)
    ppr = p.find(q("pPr"))
    for c in list(p):
        if c is not ppr:
            p.remove(c)
    sm = difflib.SequenceMatcher(a=[x[:2] for x in a], b=[x[:2] for x in b], autojunk=False)
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            p.extend(_join([x[2] for x in b[j1:j2]]))
            continue
        quita = _as_deleted([x[2] for x in a[i1:i2]])
        if quita:
            d = m.tag("del")
            d.extend(quita)
            p.append(d)
        if j2 > j1:
            i = m.tag("ins")
            i.extend(_join([x[2] for x in b[j1:j2]]))
            p.append(i)
    return p


def _mark_row(tr, kind: str, m: _Marks):
    tr = copy.deepcopy(tr)
    pr = tr.find(q("trPr"))
    if pr is None:
        pr = etree.Element(q("trPr"))
        tr.insert(next((i for i, c in enumerate(tr) if c.tag == q("tc")), 0), pr)
    pr.append(m.tag(kind))
    for p in list(tr.iter(q("p"))):
        p.getparent().replace(p, _mark_paragraph(p, kind, m))
    return tr


def _diff_table(old, new, m: _Marks):
    fa, fb = old.findall(q("tr")), new.findall(q("tr"))
    cols = lambda t: len(t.find(q("tr")).findall(q("tc"))) if t.find(q("tr")) is not None else 0      # noqa: E731
    if cols(old) != cols(new):
        return None
    out = copy.deepcopy(new)
    for tr in out.findall(q("tr")):
        out.remove(tr)
    key = lambda tr: "\u0001".join(_text(c) for c in tr.findall(q("tc")))                             # noqa: E731
    sm = difflib.SequenceMatcher(a=[key(t) for t in fa], b=[key(t) for t in fb], autojunk=False)
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            out.extend(copy.deepcopy(t) for t in fb[j1:j2])
            continue
        par = min(i2 - i1, j2 - j1) if op == "replace" else 0
        for k in range(par):
            tr = copy.deepcopy(fb[j1 + k])
            for ca, cb in zip(fa[i1 + k].findall(q("tc")), tr.findall(q("tc")), strict=False):
                pa, pb = ca.find(q("p")), cb.find(q("p"))
                if pa is not None and pb is not None and _text(pa) != _text(pb):
                    cb.replace(pb, _diff_paragraph(pa, pb, m))
            out.append(tr)
        out.extend(_mark_row(t, "del", m) for t in fa[i1 + par:i2])
        out.extend(_mark_row(t, "ins", m) for t in fb[j1 + par:j2])
    return out


def _body(data: bytes):
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        root = etree.fromstring(z.read("word/document.xml"), etree.XMLParser(resolve_entities=False, no_network=True))
    return root, root.find(q("body"))


def redline(before: bytes, after: bytes, *, author: str = "Andromeda", date: str | None = None) -> bytes:
    """El DOCX nuevo con lo que cambió respecto al anterior como control de cambios de Word."""
    from datetime import UTC, datetime
    m = _Marks(author, date or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"))
    _, ba = _body(before)
    root, bb = _body(after)
    a, b = ([e for e in x if e.tag in (q("p"), q("tbl"))] for x in (ba, bb))

    def key(e) -> str:
        if e.tag == q("tbl"):
            return "T" + "\u0002".join("\u0001".join(_text(c) for c in tr.findall(q("tc"))) for tr in e.findall(q("tr")))
        st = e.find(f"{q('pPr')}/{q('pStyle')}")
        dib = "".join(f"[{d.get('descr', '')}|{d.get('name', '')}]" for d in e.iter("{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}docPr"))
        return "P" + (st.get(q("val")) if st is not None else "") + "|" + "\u0003".join(w + f.decode() for w, f, _ in _pieces(e) if not w.startswith("\u0000")) + dib
    nuevo = []
    sm = difflib.SequenceMatcher(a=[key(e) for e in a], b=[key(e) for e in b], autojunk=False)
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            nuevo += b[j1:j2]
            continue
        viejos, nuevos = a[i1:i2], b[j1:j2]
        while viejos or nuevos:
            x, y = (viejos[0] if viejos else None), (nuevos[0] if nuevos else None)
            if x is not None and y is not None and x.tag == y.tag:
                igual = _diff_table(x, y, m) if x.tag == q("tbl") else _diff_paragraph(x, y, m) if _close(x, y) else None
                if igual is not None:
                    nuevo.append(igual)
                    viejos, nuevos = viejos[1:], nuevos[1:]
                    continue
            if x is not None and (y is None or len(viejos) >= len(nuevos)):
                nuevo.append(_whole(x, "del", m))
                viejos = viejos[1:]
            else:
                nuevo.append(_whole(y, "ins", m))
                nuevos = nuevos[1:]
    cola = [e for e in bb if e.tag not in (q("p"), q("tbl"))]
    for e in list(bb):
        bb.remove(e)
    bb.extend([e for e in nuevo if e is not None] + cola)
    return replace_parts(after, {"word/document.xml": etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)})


def _close(x, y) -> bool:
    """¿El mismo párrafo retocado, o dos distintos?"""
    a, b = _text(x), _text(y)
    return not (a or b) or difflib.SequenceMatcher(None, a[:2000], b[:2000]).ratio() > 0.4


def _whole(e, kind: str, m: _Marks):
    if e.tag == q("tbl"):
        t = copy.deepcopy(e)
        for tr in t.findall(q("tr")):
            t.replace(tr, _mark_row(tr, kind, m))
        return t
    return _mark_paragraph(e, kind, m)


def replace_parts(data: bytes, parts: dict[str, bytes]) -> bytes:
    """El mismo ZIP con esas partes cambiadas; las demás pasan byte a byte."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as a, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as b:
        for i in a.infolist():
            b.writestr(i, parts.get(i.filename, a.read(i)) if i.filename in parts else a.read(i))
    return out.getvalue()


def resolve(data: bytes, *, accept: bool) -> str:
    """Texto que queda al aceptar (o rechazar) todos los cambios."""
    _, body = _body(data)
    fuera, dentro = (q("del"), q("ins")) if accept else (q("ins"), q("del"))
    for tr in list(body.iter(q("tr"))):
        if tr.find(f"{q('trPr')}/{fuera}") is not None:
            tr.getparent().remove(tr)
    lineas, junta = [], ""
    for p in body.iter(q("p")):
        t = "".join(x.text or "" for x in p.iter(q("t"), q("delText")) if not any(a.tag == fuera for a in x.iterancestors()))
        marca = p.find(f"{q('pPr')}/{q('rPr')}/{fuera}")
        junta += t
        if marca is None:
            lineas.append(junta)
            junta = ""
    _ = dentro
    return "\n".join(x for x in [*lineas, junta] if x)


def problems(data: bytes) -> list[str]:
    """Defectos del paquete: XML roto, cambios sin autor o fecha, ids repetidos, texto borrado en `w:t`, gráficos sin libro o desincronizados."""
    from app.environments import office_chart as OC
    out: list[str] = []
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        nombres = set(z.namelist())
        for n in nombres:
            if n.endswith((".xml", ".rels")):
                try:
                    etree.fromstring(z.read(n), etree.XMLParser(resolve_entities=False, no_network=True))
                except etree.XMLSyntaxError:
                    out.append(f"{n}: XML no válido")
        if out:
            return out
        root = etree.fromstring(z.read("word/document.xml"), etree.XMLParser(resolve_entities=False, no_network=True))
        ids = []
        for e in root.iter(q("ins"), q("del")):
            ids.append(e.get(q("id")))
            if not e.get(q("author")) or not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", e.get(q("date")) or ""):
                out.append("un cambio no lleva autor o fecha")
            if e.tag == q("del") and any(True for _ in e.iter(q("t"))):
                out.append("texto borrado guardado como texto normal")
        if len(ids) != len(set(ids)):
            out.append("ids de cambio repetidos")
        for n in sorted(nombres):
            if not OC.CHART_PART.match(n):
                continue
            rel = n.replace("charts/", "charts/_rels/") + ".rels"
            libro = next((r.get("Target") for r in etree.fromstring(z.read(rel), etree.XMLParser(resolve_entities=False, no_network=True)) if r.get("Type", "").endswith("/package")), None) if rel in nombres else None
            ruta = "word/" + libro.removeprefix("../") if libro and not libro.startswith("/") else (libro or "")[1:]
            if ruta not in nombres:
                out.append(f"{n}: sin su libro de datos")
            else:
                out += [f"{n}: {p}" for p in OC.problems(z.read(n), z.read(ruta))]
    return out


def set_chart(data: bytes, n: int, chart: dict) -> bytes:
    """Cambia los datos del gráfico `n` (desde 1) en el XML y en su libro a la vez."""
    from app.environments import office_chart as OC
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        x, b = OC.update(z.read(f"word/charts/chart{n}.xml"), chart)
    return replace_parts(data, {f"word/charts/chart{n}.xml": x, f"word/embeddings/Microsoft_Excel_Sheet{n}.xlsx": b})
