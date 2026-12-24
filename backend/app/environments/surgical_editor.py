"""surgical_editor.py — cambiar una pieza de un Word, un PowerPoint o un Excel que ya existe, sin rehacer el archivo.

Cuatro pasos: el modelo propone operaciones, `locate` encuentra cada pieza (por su id o por su texto), `apply` la cambia dentro de sus propios
tramos (la negrita, el color y el tamaño se quedan) y se valida el resultado: si el archivo sale peor de lo que entró, no se devuelve.

Ids. Word: `p3` párrafo, `t1` tabla, `t1.r2` fila, `t1.r2.c1` celda, `hf1.p1` cabecera o pie. PowerPoint: `s2` diapositiva, `s2.5` forma
(su id de PowerPoint), `s2.5.p1` párrafo, `s2.5.r1.c2` celda, `s2.notes`. Excel: `Hoja!B3`, `Hoja!A1:C4`, `Hoja!5` filas, `Hoja!C` columnas.
Todos se resuelven ANTES de tocar nada: borrar `p3` no convierte `p4` en otra cosa dentro de la misma llamada."""
from __future__ import annotations

import copy
import io
import re

from app.environments import xlsx_patch as X
from app.environments.surgical_xlsx import EditError, XlsxEditor

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
KINDS = ("docx", "pptx", "xlsx")
MAX_OPS, MAX_TEXT, MAX_OUTLINE = 60, 20_000, 400
OPS = ("replace", "find_replace", "insert_after", "insert_before", "delete", "move", "set_chart", "set_image")


# ── texto dentro de sus tramos ──
def _nodes(p, ns: str) -> list:
    return [t for t in p.iter(ns + "t") if not any(a.tag in (W + "del", W + "moveFrom") for a in t.iterancestors())]


def text_of(p, ns: str) -> str:
    return "".join(t.text or "" for t in _nodes(p, ns))


def retext(p, ns: str, nuevo: str) -> bool:
    """Deja `nuevo` en el párrafo cambiando solo los tramos que difieren: lo que no cambia conserva su formato, y lo nuevo toma el de donde cae."""
    nuevo = re.sub(r"\s*\n\s*", " ", nuevo)
    ts = _nodes(p, ns)
    viejo = "".join(t.text or "" for t in ts)
    if viejo == nuevo:
        return False
    if not ts:
        r = p.makeelement(ns + "r", {})
        fin = p.find(ns + "endParaRPr")
        p.append(r) if fin is None else fin.addprevious(r)
        t = r.makeelement(ns + "t", {})
        r.append(t)
        ts = [t]
    a = 0
    while a < min(len(viejo), len(nuevo)) and viejo[a] == nuevo[a]:
        a += 1
    b = 0
    while b < min(len(viejo), len(nuevo)) - a and viejo[-1 - b] == nuevo[-1 - b]:
        b += 1
    while a and viejo[a - 1:a].isalnum() and (viejo[a:a + 1].isalnum() or nuevo[a:a + 1].isalnum()):      # palabras enteras: media palabra en negrita no
        a -= 1
    ini, fin, meter = a, len(viejo) - b, nuevo[a:len(nuevo) - b]
    pos, puesto = 0, False
    for k, t in enumerate(ts):
        s = t.text or ""
        i, j = pos, pos + len(s)
        pos = j
        ultimo = k == len(ts) - 1
        if j < ini or (j == ini and not ultimo and fin > ini) or (i >= fin and puesto):
            continue
        x, y = max(0, min(len(s), ini - i)), max(0, min(len(s), fin - i))
        t.text = s[:x] + ("" if puesto else meter) + s[y:]
        puesto = True
        if ns == W:
            t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
    return True


def _clone_paragraph(p, ns: str, texto: str):
    """Un párrafo nuevo con el estilo de `p` y el formato de su primer tramo con letras."""
    q = copy.deepcopy(p)
    con_texto = [r for r in q.iter(ns + "r") if r.find(ns + "t") is not None]
    for h in list(q):
        if h.tag not in (ns + "pPr", ns + "endParaRPr"):
            q.remove(h)
    if ns == W and (pr := q.find(W + "pPr")) is not None:
        for s in pr.findall(W + "sectPr"):
            pr.remove(s)
    r = con_texto[0] if con_texto else q.makeelement(ns + "r", {})
    for h in list(r):
        if h.tag not in (ns + "rPr", ns + "t"):
            r.remove(h)
    for t in r.findall(ns + "t")[1:]:
        r.remove(t)
    fin = q.find(ns + "endParaRPr")
    q.append(r) if fin is None else fin.addprevious(r)
    if r.find(ns + "t") is None:
        r.append(r.makeelement(ns + "t", {}))
    r.find(ns + "t").text = ""
    retext(q, ns, texto)
    return q


def _lines(op: dict) -> list[str]:
    v = op.get("text", "")
    v = "\n".join(map(str, v)) if isinstance(v, list) else str(v)
    if len(v) > MAX_TEXT:
        raise EditError("texto demasiado largo para una sola pieza")
    return v.split("\n")


def _find_replace(ps: list, ns: str, op: dict) -> int:
    f = str(op.get("find") or "")
    if not f:
        raise EditError("«find_replace» necesita «find»")
    n = 0
    for p in ps:
        s = text_of(p, ns)
        if f in s:
            n += s.count(f)
            retext(p, ns, s.replace(f, str(op.get("text", ""))))
    if not n:
        raise EditError(f"no encuentro «{f[:60]}»")
    return n


def _norm(s) -> str:
    return re.sub(r"\s+", " ", str(s)).strip(" «»\"'.:").casefold()


def _locate(piezas: list[dict], target) -> dict:
    """La pieza de ese id o, si no es un id, la única que tiene ese texto."""
    t = str(target or "").strip()
    if not t:
        raise EditError("falta «target»: el id de la pieza (sale de outline) o su texto")
    if x := next((p for p in piezas if p["id"].casefold() == t.casefold()), None):
        return x
    n = _norm(t)
    igual = [p for p in piezas if p.get("text") and _norm(p["text"]) == n]
    casi = igual or [p for p in piezas if n and len(n) > 3 and n in _norm(p.get("text") or "")]
    if len(casi) == 1:
        return casi[0]
    if casi:
        raise EditError(f"«{t[:60]}» está en varias piezas: di cuál con su id ({', '.join(p['id'] for p in casi[:8])})")
    raise EditError(f"no hay ninguna pieza «{t[:60]}»")


def _pub(p: dict) -> dict:
    return {k: (v[:200] if isinstance(v, str) else v) for k, v in p.items() if not k.startswith("_")}


# ── Word ──
class _Docx:
    def __init__(self, data: bytes):
        from docx import Document
        self.doc = Document(io.BytesIO(data))
        self.piezas: list[dict] = []
        n = {"p": 0, "t": 0}
        for e in self.doc.element.body:
            if e.tag == W + "p":
                n["p"] += 1
                self._p(e, f"p{n['p']}")
            elif e.tag == W + "tbl":
                n["t"] += 1
                self._t(e, f"t{n['t']}")
        vistos = set()
        for s in self.doc.sections:
            for z in (s.header, s.footer, s.first_page_header, s.first_page_footer):
                if z.is_linked_to_previous or z._element in vistos:              # noqa: SLF001
                    continue
                vistos.add(z._element)                                           # noqa: SLF001
                for k, p in enumerate(z._element.iter(W + "p"), 1):              # noqa: SLF001
                    self.piezas.append({"id": f"hf{len(vistos)}.p{k}", "kind": "header" if z in (s.header, s.first_page_header) else "footer", "text": text_of(p, W), "_e": p})

    def _p(self, e, i: str) -> None:
        st = e.find(f"{W}pPr/{W}pStyle")
        nombre = ""
        if st is not None:
            nombre = next((s.name for s in self.doc.styles if s.style_id == st.get(W + "val")), "") or ""
        m = re.match(r"(?:heading|título|titre|überschrift|标题|títol) ?(\d)", nombre, re.I)
        objeto = "chart" if any(x.tag.endswith("}chart") for x in e.iter() if isinstance(x.tag, str)) else "image" if next(e.iter(W + "drawing", W + "pict"), None) is not None else None
        self.piezas.append({"id": i, "kind": objeto or ("title" if nombre.lower() in ("title", "título") else "heading" if m else "list" if e.find(f"{W}pPr/{W}numPr") is not None or "list" in nombre.lower() else "paragraph"),
                            **({"level": int(m[1])} if m else {}), "text": text_of(e, W), "_e": e})

    def _t(self, e, i: str) -> None:
        self.piezas.append({"id": i, "kind": "table", "rows": len(e.findall(W + "tr")), "_e": e})
        for r, tr in enumerate(e.findall(W + "tr"), 1):
            self.piezas.append({"id": f"{i}.r{r}", "kind": "row", "text": " | ".join(" ".join(text_of(p, W) for p in tc.iter(W + "p")) for tc in tr.findall(W + "tc")), "_e": tr})
            for c, tc in enumerate(tr.findall(W + "tc"), 1):
                self.piezas.append({"id": f"{i}.r{r}.c{c}", "kind": "cell", "text": "\n".join(text_of(p, W) for p in tc.iter(W + "p")), "_e": tc})

    def outline(self) -> list[dict]:
        return [_pub(p) for p in self.piezas if p["kind"] != "cell" and (p.get("text") or p["kind"] in ("table", "image", "chart"))]

    def paragraphs(self) -> list:
        return [p for raiz in {id(x): x for x in [self.doc.element.body, *[y["_e"] for y in self.piezas if y["kind"] in ("header", "footer")]]}.values() for p in raiz.iter(W + "p")]

    def run(self, op: dict, x: dict | None) -> str:
        o = op["op"]
        if o == "find_replace":
            return f"{_find_replace(self.paragraphs() if x is None else list(x['_e'].iter(W + 'p')), W, op)} cambios de texto"
        e, k = x["_e"], x["kind"]
        if o == "replace":
            if k in ("table", "row"):
                filas = op.get("rows") or ([op["cells"]] if op.get("cells") else None)
                if not filas:
                    raise EditError(f"para cambiar {x['id']} da «rows» o «cells»")
                self._filas(e if k == "table" else None, e if k == "row" else None, filas)
                return f"{x['id']} cambiada"
            ps = list(e.iter(W + "p")) if k == "cell" else [e]
            ls = _lines(op)
            if k not in ("cell", "paragraph", "list") and len(ls) > 1:
                ls = [" ".join(ls)]
            self._parrafos(ps, ls, celda=k == "cell")
            return f"{x['id']} cambiado"
        if o == "delete":
            quitar = [e]
            if op.get("section"):
                if k not in ("heading", "title"):
                    raise EditError("«section» es para títulos: quita el título y todo lo que cuelga de él")
                niveles = {id(p["_e"]): p.get("level", 0) for p in self.piezas if p["kind"] in ("heading", "title")}
                s = e.getnext()
                while s is not None and s.tag != W + "sectPr" and not (id(s) in niveles and niveles[id(s)] <= x.get("level", 0)):
                    quitar.append(s)
                    s = s.getnext()
            for q in quitar:
                self._quita(q)
            return f"{x['id']} quitado" + (f" con {len(quitar) - 1} piezas" if len(quitar) > 1 else "")
        if o in ("insert_after", "insert_before"):
            return self._mete(op, x, despues=o == "insert_after")
        if o == "move":
            d = _locate(self.piezas, op.get("to"))
            if k in ("cell", "header", "footer") or d["kind"] in ("cell", "header", "footer") or (k == "row") != (d["kind"] == "row") or d["_e"] is e:
                raise EditError(f"{x['id']} no se puede mover ahí")
            d["_e"].addnext(e)
            return f"{x['id']} movido detrás de {d['id']}"
        if o == "set_chart":
            if k != "chart":
                raise EditError(f"{x['id']} no es un gráfico")
            from app.environments import office_chart
            rid = next(c.get(R + "id") for c in e.iter() if isinstance(c.tag, str) and c.tag.endswith("}chart"))
            parte = self.doc.part.related_parts[rid]
            xml, libro = office_chart.update(parte.blob, _chart(op))
            parte._blob = xml                                                    # noqa: SLF001
            for r in parte.rels.values():
                if r.reltype.endswith("/package"):
                    r.target_part._blob = libro                                  # noqa: SLF001
            return f"datos del gráfico {x['id']} cambiados"
        rid = next((b.get(R + "embed") for b in e.iter(A + "blip")), None)
        if not rid:
            raise EditError(f"{x['id']} no es una imagen")
        nuevo, _ = self.doc.part.get_or_add_image(io.BytesIO(op["_image"]))
        for b in e.iter(A + "blip"):
            b.set(R + "embed", nuevo)
        return f"imagen {x['id']} cambiada"

    @staticmethod
    def _parrafos(ps: list, lineas: list[str], *, celda: bool) -> None:
        for p, s in zip(ps, lineas, strict=False):
            retext(p, W, s)
        ult = ps[min(len(ps), len(lineas)) - 1]
        for s in lineas[len(ps):]:
            n = _clone_paragraph(ult, W, s)
            ult.addnext(n)
            ult = n
        for p in ps[len(lineas):] if celda else []:
            p.getparent().remove(p)

    def _quita(self, e) -> None:
        if e.tag == W + "tc":
            self._parrafos(list(e.iter(W + "p")), [""], celda=True)              # una celda se vacía: quitarla rompería la fila
            return
        padre = e.getparent()
        if e.tag == W + "tr" and len(padre.findall(W + "tr")) == 1:
            e = padre
            padre = e.getparent()
        sec = e.find(f"{W}pPr/{W}sectPr") if e.tag == W + "p" else None
        if sec is not None or padre.tag != W + "body" and e.tag == W + "p" and len(padre.findall(W + "p")) == 1:
            for h in list(e):                                                    # lleva el salto de sección, o es el único párrafo de su caja: se vacía
                if h.tag != W + "pPr":
                    e.remove(h)
            return
        padre.remove(e)

    def _filas(self, tabla, fila, filas: list) -> None:
        trs = tabla.findall(W + "tr") if tabla is not None else [fila]
        if not trs or any(not isinstance(f, list) for f in filas):
            raise EditError("«rows» es una lista de filas, y cada fila, una lista de celdas")
        for tr, vals in zip(trs, filas, strict=False):
            self._celdas(tr, vals)
        ult = trs[min(len(trs), len(filas)) - 1]
        for vals in filas[len(trs):]:
            n = copy.deepcopy(trs[-1])
            self._celdas(n, vals)
            ult.addnext(n)
            ult = n
        for tr in trs[len(filas):] if tabla is not None else []:
            tabla.remove(tr)

    def _celdas(self, tr, vals: list) -> None:
        tcs = tr.findall(W + "tc")
        if len(vals) > len(tcs):
            raise EditError(f"la fila tiene {len(tcs)} celdas y das {len(vals)}")
        for tc, v in zip(tcs, vals, strict=False):
            self._parrafos(list(tc.iter(W + "p")), str("" if v is None else v).split("\n"), celda=True)

    def _mete(self, op: dict, x: dict, *, despues: bool) -> str:
        e, k = x["_e"], x["kind"]
        if k in ("header", "footer"):
            raise EditError("en una cabecera o un pie, cambia el texto que hay")
        if k in ("row", "cell"):
            tr = e if k == "row" else e.getparent()
            filas = op.get("rows") or ([op["cells"]] if op.get("cells") else None)
            if not filas:
                raise EditError("para meter filas da «cells» o «rows»")
            modelo = tr.getnext() if tr.getprevious() is None or tr.getprevious().tag != W + "tr" else tr
            modelo = tr if modelo is None or modelo.tag != W + "tr" else modelo   # detrás de la cabecera, la fila nueva se parece a las de datos
            for vals in reversed(filas) if despues else filas:
                n = copy.deepcopy(modelo)
                self._celdas(n, [*vals, *[""] * (len(n.findall(W + "tc")) - len(vals))])
                tr.addnext(n) if despues else tr.addprevious(n)
            return f"{len(filas)} filas nuevas junto a {x['id']}"
        nuevos = []
        estilo = str(op.get("style") or "")
        if op.get("rows"):
            t = self.doc.add_table(len(op["rows"]), max(len(f) for f in op["rows"]))
            vieja = next((p["_e"] for p in self.piezas if p["kind"] == "table"), None)
            if vieja is not None and vieja.find(W + "tblPr") is not None:         # como las demás tablas del documento
                t._tbl.replace(t._tbl.tblPr, copy.deepcopy(vieja.find(W + "tblPr")))      # noqa: SLF001
            elif "Table Grid" in [s.name for s in self.doc.styles]:
                t.style = "Table Grid"
            self._filas(t._tbl, None, op["rows"])                                # noqa: SLF001
            for r in t.rows[0].cells:
                for p in r.paragraphs:
                    for q in p.runs:
                        q.bold = True
            nuevos = [t._tbl]                                                    # noqa: SLF001
        elif op.get("_image"):
            from docx.shared import Emu
            s = self.doc.sections[-1]
            p = self.doc.add_paragraph()
            pic = p.add_run().add_picture(io.BytesIO(op["_image"]))
            hueco = s.page_width - s.left_margin - s.right_margin
            if pic.width > hueco:
                pic.height, pic.width = Emu(int(pic.height * hueco / pic.width)), Emu(hueco)
            nuevos = [p._p]                                                      # noqa: SLF001
        else:
            for s in _lines(op):
                nuevos.append(self._parrafo(s, estilo, x))
        for n in reversed(nuevos) if despues else nuevos:
            e.addnext(n) if despues else e.addprevious(n)
        return f"{len(nuevos)} {'pieza nueva' if len(nuevos) == 1 else 'piezas nuevas'} junto a {x['id']}"

    def _parrafo(self, texto: str, estilo: str, x: dict):
        """Con el aspecto de otro igual del documento: un título como sus títulos, un párrafo como sus párrafos."""
        m = re.fullmatch(r"heading ?([1-6])", estilo.lower())
        quiere = ("heading", int(m[1])) if m else (estilo.lower() if estilo.lower() in ("list", "title") else "paragraph" if estilo or x["kind"] not in ("paragraph", "list") else x["kind"], None)
        cerca = sorted((p for p in self.piezas if p["kind"] == quiere[0] and p.get("level") == quiere[1] and p.get("text")), key=lambda p: abs(self.piezas.index(p) - self.piezas.index(x)))
        if cerca:
            return _clone_paragraph(cerca[0]["_e"], W, texto)
        p = self.doc.add_paragraph(texto)
        nombre = f"Heading {m[1]}" if m else {"list": "List Bullet", "title": "Title"}.get(quiere[0], "Normal")
        if nombre in [s.name for s in self.doc.styles]:
            p.style = nombre
        return p._p                                                              # noqa: SLF001

    def save(self) -> bytes:
        b = io.BytesIO()
        self.doc.save(b)
        return b.getvalue()


def _chart(op: dict) -> dict:
    c = op.get("chart") if isinstance(op.get("chart"), dict) else {}
    cats, ser = c.get("categories"), c.get("series")
    if not isinstance(cats, list) or not cats or not isinstance(ser, list) or not ser or any(not isinstance(s, dict) or len(s.get("values") or []) != len(cats) for s in ser):
        raise EditError("«chart» necesita categories y series [{name, values}] del mismo largo")
    try:
        return {"kind": c.get("kind", "bar"), "categories": [str(k) for k in cats], "series": [{"name": str(s.get("name") or ""), "values": [float(v) for v in s["values"]]} for s in ser]}
    except (TypeError, ValueError):
        raise EditError("los valores del gráfico tienen que ser números") from None


# ── PowerPoint ──
class _Pptx:
    def __init__(self, data: bytes):
        from pptx import Presentation
        self.prs = Presentation(io.BytesIO(data))
        self.piezas: list[dict] = []
        for n, s in enumerate(self.prs.slides, 1):
            t = s.shapes.title
            self.piezas.append({"id": f"s{n}", "kind": "slide", "text": t.text_frame.text if t is not None else "", "layout": s.slide_layout.name, "_s": s})
            for sh in self._formas(s.shapes):
                self._forma(s, sh, f"s{n}.{sh.shape_id}")
            if s.has_notes_slide and s.notes_slide.notes_text_frame is not None:
                self.piezas.append({"id": f"s{n}.notes", "kind": "notes", "text": s.notes_slide.notes_text_frame.text, "_e": s.notes_slide.notes_text_frame._txBody, "_s": s})      # noqa: SLF001

    def _formas(self, shapes):
        for sh in shapes:
            yield sh
            if sh.shape_type == 6:                                               # grupo
                yield from self._formas(sh.shapes)

    def _forma(self, s, sh, i: str) -> None:
        base = {"_s": s, "_sh": sh}
        if getattr(sh, "has_chart", False) and sh.has_chart:
            self.piezas.append({"id": i, "kind": "chart", "text": ", ".join(map(str, sh.chart.plots[0].categories))[:160] if len(sh.chart.plots) else "", **base})
        elif getattr(sh, "has_table", False) and sh.has_table:
            self.piezas.append({"id": i, "kind": "table", "rows": len(sh.table.rows), **base})
            for r, fila in enumerate(sh.table.rows, 1):
                self.piezas.append({"id": f"{i}.r{r}", "kind": "row", "text": " | ".join(c.text for c in fila.cells), "_tr": fila._tr, **base})      # noqa: SLF001
                for c, cel in enumerate(fila.cells, 1):
                    self.piezas.append({"id": f"{i}.r{r}.c{c}", "kind": "cell", "text": cel.text, "_e": cel.text_frame._txBody, **base})      # noqa: SLF001
        elif sh.shape_type == 13:
            self.piezas.append({"id": i, "kind": "image", **base})
        elif sh.has_text_frame:
            tb = sh.text_frame._txBody                                           # noqa: SLF001
            self.piezas.append({"id": i, "kind": "title" if s.shapes.title is not None and sh.shape_id == s.shapes.title.shape_id else "text", "text": sh.text_frame.text, "_e": tb, **base})
            ps = tb.findall(A + "p")
            if len(ps) > 1:
                self.piezas += [{"id": f"{i}.p{k}", "kind": "line", "text": text_of(p, A), "_p": p, "_e": tb, **base} for k, p in enumerate(ps, 1)]
        else:
            self.piezas.append({"id": i, "kind": "shape", **base})

    def outline(self) -> list[dict]:
        return [_pub(p) for p in self.piezas if p["kind"] not in ("cell", "shape") and (p.get("text") or p["kind"] in ("slide", "table", "image", "chart"))]

    def run(self, op: dict, x: dict | None) -> str:
        o = op["op"]
        if o == "find_replace":
            raices = [s._element for s in self.prs.slides] + [p["_e"] for p in self.piezas if p["kind"] == "notes"] if x is None else [x["_s"]._element if x["kind"] == "slide" else x.get("_p", x.get("_e")) if x.get("_e") is not None else x["_sh"]._element]      # noqa: SLF001
            return f"{_find_replace([p for r in raices for p in ([r] if r.tag == A + 'p' else r.iter(A + 'p'))], A, op)} cambios de texto"
        k = x["kind"]
        if o == "replace":
            if k in ("table", "row"):
                self._filas(x, op.get("rows") or ([op["cells"]] if op.get("cells") else None))
                return f"{x['id']} cambiada"
            if k == "slide":
                x = next((p for p in self.piezas if p["kind"] == "title" and p["_s"] is x["_s"]), None)
            if x is None or x.get("_e") is None:
                raise EditError(f"{op['target']} no tiene texto que cambiar")
            self._parrafos([x["_p"]] if "_p" in x else x["_e"].findall(A + "p"), _lines(op), linea="_p" in x)
            return f"{x['id']} cambiado"
        if o == "delete":
            if k == "slide":
                self._quita_slide(x["_s"])
            elif k in ("cell", "notes"):
                self._parrafos(x["_e"].findall(A + "p"), [""])
            elif k == "row":
                if len(x["_tr"].getparent().findall(A + "tr")) == 1:
                    raise EditError("es la única fila: quita la tabla")
                x["_tr"].getparent().remove(x["_tr"])
            elif k == "line":
                if len(x["_e"].findall(A + "p")) == 1:
                    self._parrafos([x["_p"]], [""])
                else:
                    x["_e"].remove(x["_p"])
            else:
                x["_sh"]._element.getparent().remove(x["_sh"]._element)          # noqa: SLF001
            return f"{x['id']} quitado"
        if o == "move":
            if k != "slide":
                raise EditError("solo se mueven diapositivas; para otra cosa, quítala y ponla")
            return self._mueve(x, op.get("to"))
        if o in ("insert_after", "insert_before"):
            return self._mete(op, x, despues=o == "insert_after")
        if o == "set_chart":
            if k != "chart":
                raise EditError(f"{x['id']} no es un gráfico")
            from app.environments import office_chart
            parte = x["_sh"].chart.part
            c = _chart(op)
            parte.chart.replace_data(office_chart.data(c))
            return f"datos del gráfico {x['id']} cambiados"
        if k != "image":
            raise EditError(f"{x['id']} no es una imagen")
        _, rid = x["_s"].part.get_or_add_image_part(io.BytesIO(op["_image"]))
        for b in x["_sh"]._element.iter(A + "blip"):                             # noqa: SLF001
            b.set(R + "embed", rid)
        return f"imagen {x['id']} cambiada"

    @staticmethod
    def _parrafos(ps: list, lineas: list[str], *, linea: bool = False) -> None:
        for p, s in zip(ps, lineas, strict=False):
            retext(p, A, s)
        ult = ps[min(len(ps), len(lineas)) - 1]
        for s in lineas[len(ps):]:
            n = _clone_paragraph(ult, A, s)
            ult.addnext(n)
            ult = n
        for p in [] if linea else ps[len(lineas):]:
            p.getparent().remove(p)

    def _filas(self, x: dict, filas) -> None:
        tb = x["_sh"].table._tbl                                                 # noqa: SLF001
        trs = tb.findall(A + "tr") if x["kind"] == "table" else [x["_tr"]]
        if not filas or any(not isinstance(f, list) for f in filas):
            raise EditError(f"para cambiar {x['id']} da «rows» o «cells»")
        if max(map(len, filas)) > len(trs[0].findall(A + "tc")):
            raise EditError(f"la tabla tiene {len(trs[0].findall(A + 'tc'))} columnas")
        for i, vals in enumerate(filas):
            tr = trs[i] if i < len(trs) else copy.deepcopy(trs[-1])
            if i >= len(trs):
                (tb.findall(A + "tr")[-1]).addnext(tr)
            for tc, v in zip(tr.findall(A + "tc"), vals, strict=False):
                self._parrafos(tc.findall(f"{A}txBody/{A}p"), str("" if v is None else v).split("\n"))
        for tr in trs[len(filas):] if x["kind"] == "table" else []:
            tb.remove(tr)

    def _lista(self):
        return self.prs.slides._sldIdLst                                         # noqa: SLF001

    def _sld(self, s):
        return next(e for e in self._lista() if self.prs.part.related_part(e.rId) is s.part)

    def _quita_slide(self, s) -> None:
        if len(self._lista()) == 1:
            raise EditError("es la única diapositiva: cambia su contenido en vez de quitarla")
        e = self._sld(s)
        self.prs.part.drop_rel(e.rId)
        self._lista().remove(e)

    def _mueve(self, x: dict, a) -> str:
        e, xs = self._sld(x["_s"]), list(self._lista())
        if isinstance(a, int) or str(a).isdigit():
            i = max(1, min(int(a), len(xs)))
            xs.remove(e)
            xs.insert(i - 1, e)
            self._lista()[:] = xs
            return f"{x['id']} pasa a ser la {i}"
        d = _locate([p for p in self.piezas if p["kind"] == "slide"], a)
        self._sld(d["_s"]).addnext(e)
        return f"{x['id']} pasa detrás de {d['id']}"

    def _mete(self, op: dict, x: dict, *, despues: bool) -> str:
        k = x["kind"]
        if k == "slide":
            s = self._nueva(op, x["_s"])
            (self._sld(x["_s"]).addnext if despues else self._sld(x["_s"]).addprevious)(self._sld(s))
            return f"diapositiva nueva junto a {x['id']}"
        if k in ("row", "cell"):
            tr = x.get("_tr") if k == "row" else x["_e"].getparent().getparent()
            filas = op.get("rows") or ([op["cells"]] if op.get("cells") else None)
            if not filas or max(map(len, filas)) > len(tr.findall(A + "tc")):
                raise EditError("para meter filas da «cells» o «rows», sin más columnas que la tabla")
            trs = tr.getparent().findall(A + "tr")
            modelo = trs[1] if tr is trs[0] and len(trs) > 1 else tr
            for vals in reversed(filas) if despues else filas:
                n = copy.deepcopy(modelo)
                for j, tc in enumerate(n.findall(A + "tc")):
                    self._parrafos(tc.findall(f"{A}txBody/{A}p"), [str(vals[j]) if j < len(vals) and vals[j] is not None else ""])
                tr.addnext(n) if despues else tr.addprevious(n)
            return f"{len(filas)} filas nuevas junto a {x['id']}"
        if x.get("_e") is None:
            raise EditError(f"junto a {x['id']} solo se puede meter una diapositiva: usa su id (s1, s2…)")
        ps = x["_e"].findall(A + "p")
        ref = x.get("_p", ps[-1] if despues else ps[0])
        for s in reversed(_lines(op)) if despues else _lines(op):
            n = _clone_paragraph(ref, A, s)
            ref.addnext(n) if despues else ref.addprevious(n)
        return f"texto añadido a {x['id']}"

    def _nueva(self, op: dict, hermana):
        """Una diapositiva del mismo patrón: el diseño de su hermana si tiene título y cuerpo; si no, el del patrón que los tenga."""
        def cuerpo(l):                                                           # noqa: E741
            return next((p for p in l.placeholders if p.placeholder_format.type is not None and int(p.placeholder_format.type) in (2, 7)), None)
        ls = [hermana.slide_layout, *self.prs.slide_layouts]
        titulo, puntos = str(op.get("title") or ""), op.get("bullets") or [t for t in _lines(op) if t]
        if not titulo:
            raise EditError("una diapositiva nueva necesita «title» (y «bullets» o «text»)")
        con_sitio = next((l for l in ls if any(p.placeholder_format.type is not None and int(p.placeholder_format.type) in (1, 3) for p in l.placeholders) and (cuerpo(l) is not None or not puntos)), None)      # noqa: E741
        if con_sitio is None:
            return self._gemela(hermana, titulo, [str(p) for p in puntos])
        s = self.prs.slides.add_slide(con_sitio)
        s.shapes.title.text_frame.text = titulo
        c = cuerpo(s)
        if c is not None:
            c.text_frame.text = "\n".join(map(str, puntos)) if puntos else ""
        for p in list(s.placeholders):                                           # «Haz clic para añadir…» no se queda en ninguna diapositiva
            if p.has_text_frame and not p.text_frame.text.strip():
                p._element.getparent().remove(p._element)                        # noqa: SLF001
        if op.get("notes"):
            s.notes_slide.notes_text_frame.text = str(op["notes"])
        return s

    def _gemela(self, hermana, titulo: str, puntos: list[str]):
        """Presentación dibujada con cajas sueltas (sin huecos en el patrón): se copia la hermana, solo con sus formas y sus dos textos grandes."""
        s = self.prs.slides.add_slide(hermana.slide_layout)
        for p in list(s.shapes):
            p._element.getparent().remove(p._element)                            # noqa: SLF001
        bg = hermana._element.cSld.find("{http://schemas.openxmlformats.org/presentationml/2006/main}bg")      # noqa: SLF001
        if bg is not None:
            s._element.cSld.insert(0, copy.deepcopy(bg))                         # noqa: SLF001
        textos = sorted((q for q in hermana.shapes if q.has_text_frame and q.text_frame.text.strip()), key=lambda q: -max((r.font.size or 0 for p in q.text_frame.paragraphs for r in p.runs), default=0))
        if not textos:
            raise EditError("esa diapositiva no tiene texto del que copiar el estilo: elige otra como referencia")
        tit = textos[0]
        resto = [q for q in textos[1:] if q.top >= tit.top]
        cpo = max(resto, key=lambda q: q.width * q.height, default=None)
        for q in hermana.shapes:
            if q.has_text_frame and q.text_frame.text.strip() and q is not tit and q is not cpo or q.shape_type in (6, 13) or getattr(q, "has_chart", False) or getattr(q, "has_table", False):
                continue
            if any(k.startswith(R) for e in q._element.iter() for k in e.attrib):      # noqa: SLF001 — apunta a otra parte: aquí no la tendría
                continue
            n = copy.deepcopy(q._element)                                        # noqa: SLF001
            s.shapes._spTree.append(n)                                           # noqa: SLF001
            if q is tit or q is cpo:
                self._parrafos([p for p in n.iter(A + "p")], [titulo] if q is tit else puntos or [""])
        return s

    def save(self) -> bytes:
        b = io.BytesIO()
        self.prs.save(b)
        return b.getvalue()


# ── API ──
def kind_of(name: str) -> str:
    e = str(name).rsplit(".", 1)[-1].lower()
    if e == "xlsm":
        return "xlsx"
    if e not in KINDS:
        raise EditError("solo se editan archivos .docx, .pptx y .xlsx")
    return e


def _open(data: bytes, kind: str):
    X._read(data)                                                                # noqa: SLF001 — topes de tamaño y zip válido, antes de abrirlo con nada más
    try:
        return {"docx": _Docx, "pptx": _Pptx, "xlsx": XlsxEditor}[kind](data)
    except (EditError, X.PatchError):
        raise
    except Exception as exc:                                                     # noqa: BLE001 — archivo ajeno: cualquier rareza es «no se puede abrir»
        raise EditError(f"no se puede abrir el .{kind}: puede estar dañado o protegido con contraseña") from exc


def outline(data: bytes, kind: str, *, limit: int = MAX_OUTLINE) -> list[dict]:
    """Las piezas con su id: lo que el modelo necesita para decir qué cambia."""
    return _open(data, kind).outline()[:limit]


def _defectos(data: bytes, kind: str) -> set[str]:
    if kind == "xlsx":
        return set(X.problems(data))
    if kind == "docx":
        from app.environments import docx_ooxml
        return set(docx_ooxml.problems(data))
    e = _Pptx(data)
    return {f"la diapositiva {n} repite ids de forma" for n, s in enumerate(e.prs.slides, 1) if len({q.shape_id for q in s.shapes}) != len(list(s.shapes))}


def apply(data: bytes, kind: str, ops: list[dict]) -> tuple[bytes, list[str]]:
    """(archivo nuevo, qué se hizo). O entran todas las operaciones o ninguna."""
    if not isinstance(ops, list) or not ops or len(ops) > MAX_OPS or any(not isinstance(o, dict) or o.get("op") not in OPS for o in ops):
        raise EditError(f"«ops» es una lista de 1 a {MAX_OPS} operaciones: {', '.join(OPS)}")
    e, hecho = _open(data, kind), []
    sitios = [None] * len(ops)
    if kind != "xlsx":
        # por su texto, «Datos» es el título; la diapositiva entera se nombra con su id, salvo al moverla o al meter otra al lado
        sin_slides = [p for p in e.piezas if p["kind"] != "slide" or p["id"] in {str(o.get("target")).strip().casefold() for o in ops}]
        con = {"move", "insert_after", "insert_before"}
        sitios = [None if o["op"] == "find_replace" and not o.get("target") else _locate(sin_slides if o["op"] not in con or kind == "docx" else [p for p in e.piezas if p["kind"] == "slide"] if o["op"] == "move" or o.get("title") else sin_slides, o.get("target")) for o in ops]
    for n, (o, x) in enumerate(zip(ops, sitios, strict=True), 1):
        if o["op"] == "set_image" and not o.get("_image"):
            raise EditError(f"operación {n}: falta la imagen")
        try:
            hecho.append(e.run(o) if kind == "xlsx" else e.run(o, x))
        except (EditError, X.PatchError) as exc:
            raise EditError(f"operación {n} ({o['op']}): {exc}") from exc
        except (AttributeError, KeyError, IndexError, TypeError) as exc:         # p. ej. cambiar una pieza que otra operación acaba de quitar
            raise EditError(f"operación {n} ({o['op']}): esa pieza ya no está o no admite el cambio") from exc
    try:
        out = e.save()
        nuevos = _defectos(out, kind) - _defectos(data, kind)
    except X.PatchError as exc:
        raise EditError(str(exc)) from exc
    if nuevos:
        raise EditError("el cambio dejaría el archivo con defectos y no se aplica: " + "; ".join(sorted(nuevos)[:5]))
    return out, hecho


def diff(a: bytes, b: bytes, kind: str) -> list[dict]:
    """Qué piezas cambian entre dos versiones: [{change: added|removed|changed, text, before?}]."""
    import difflib
    ta, tb = ([str(p.get("text") or p["kind"]) for p in outline(d, kind, limit=5000)] for d in (a, b))
    out = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, ta, tb, autojunk=False).get_opcodes():
        if op == "equal":
            continue
        pares = min(i2 - i1, j2 - j1) if op == "replace" else 0
        out += [{"change": "changed", "before": ta[i1 + k][:200], "text": tb[j1 + k][:200]} for k in range(pares)]
        out += [{"change": "removed", "text": s[:200]} for s in ta[i1 + pares:i2]]
        out += [{"change": "added", "text": s[:200]} for s in tb[j1 + pares:j2]]
    return out[:200]
