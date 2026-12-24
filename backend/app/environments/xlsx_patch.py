"""xlsx_patch.py — cambiar celdas de un .xlsx SIN reescribirlo: segmentadores, minigráficos, tablas dinámicas, gráficos, estilos y macros de otros
siguen siendo los mismos bytes.

openpyxl abre y vuelve a escribir el libro entero, y lo que no conoce lo pierde. Aquí solo se tocan `xl/worksheets/sheet*.xml` de las pestañas
con cambios, `xl/workbook.xml` (para que Excel recalcule al abrir) y, si una fórmula deja de serlo, su entrada en `xl/calcChain.xml`.
Lo que no se puede cambiar sin dañar el archivo (media fórmula matricial, una celda tapada por otra combinada, la cabecera de una tabla) se
rechaza con su motivo. `problems` es el validador: errores de fórmula, referencias rotas y partes que faltan."""
from __future__ import annotations

import datetime as dt
import io
import math
import posixpath
import re
import zipfile

from lxml import etree

S = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
P = "http://schemas.openxmlformats.org/package/2006/relationships"
ERRORS = ("#REF!", "#NAME?", "#VALUE!", "#DIV/0!", "#N/A", "#NUM!", "#NULL!")
MAX_PART, MAX_TOTAL, MAX_PARTS = 64 * 1024 * 1024, 256 * 1024 * 1024, 4000
_REF = re.compile(r"^([A-Z]{1,3})([1-9]\d{0,6})$")
_PARSER = {"resolve_entities": False, "no_network": True, "huge_tree": False, "load_dtd": False}


class PatchError(ValueError):
    pass


def q(tag: str) -> str:
    return f"{{{S}}}{tag}"


def col_index(letters: str) -> int:
    n = 0
    for ch in letters:
        n = n * 26 + ord(ch) - 64
    return n


def split_ref(ref: str) -> tuple[int, int]:
    """«B3» → (fila 3, columna 2)."""
    m = _REF.match(str(ref).replace("$", "").upper())
    if not m or col_index(m.group(1)) > 16384 or int(m.group(2)) > 1048576:
        raise PatchError(f"referencia de celda no válida: «{ref}»")
    return int(m.group(2)), col_index(m.group(1))


def _letters(c: int) -> str:
    s = ""
    while c:
        c, r = divmod(c - 1, 26)
        s = chr(65 + r) + s
    return s


def _box(rng: str) -> tuple[int, int, int, int]:
    a, _, b = rng.partition(":")
    (r1, c1), (r2, c2) = split_ref(a), split_ref(b or a)
    return r1, c1, r2, c2


def _in(box, r: int, c: int) -> bool:
    return box[0] <= r <= box[2] and box[1] <= c <= box[3]


def _xml(data: bytes, where: str):
    if re.search(rb"<!\s*(DOCTYPE|ENTITY)", data, re.I):
        raise PatchError(f"«{where}» declara entidades: no se abre")
    try:
        return etree.fromstring(data, etree.XMLParser(**_PARSER))
    except etree.XMLSyntaxError as exc:
        raise PatchError(f"«{where}» no es XML válido") from exc


def _dump(root) -> bytes:
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)


def _read(data: bytes) -> tuple[list[zipfile.ZipInfo], dict[str, bytes]]:
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        infos = z.infolist()
        if len(infos) > MAX_PARTS or sum(i.file_size for i in infos) > MAX_TOTAL or any(i.file_size > MAX_PART for i in infos):
            raise PatchError("el libro es demasiado grande para editarlo")
        return infos, {i.filename: z.read(i) for i in infos}
    except (zipfile.BadZipFile, OSError, EOFError, RuntimeError, NotImplementedError) as exc:
        raise PatchError("el archivo no es un libro de Excel válido") from exc


def _rels(parts: dict, part: str) -> dict[str, tuple[str, str]]:
    """{id: (tipo, ruta)} de las relaciones internas de una parte."""
    d, b = posixpath.split(part)
    raw = parts.get(f"{d}/_rels/{b}.rels" if d else f"_rels/{b}.rels")
    if raw is None:
        return {}
    out = {}
    for r in _xml(raw, part + ".rels").iter(f"{{{P}}}Relationship"):
        if r.get("TargetMode") != "External":
            t = r.get("Target", "")
            out[r.get("Id")] = (r.get("Type", "").rsplit("/", 1)[-1], t[1:] if t.startswith("/") else posixpath.normpath(posixpath.join(d, t)))
    return out


def _book(parts: dict) -> tuple[str, list[tuple[str, str, str]]]:
    """(ruta del libro, [(nombre, tipo, ruta)]) en el orden de las pestañas."""
    libro = next((p for t, p in _rels(parts, "").values() if t == "officeDocument"), "xl/workbook.xml")
    if libro not in parts:
        raise PatchError("no es un libro de Excel (falta el libro)")
    rels = _rels(parts, libro)
    return libro, [(s.get("name"), *rels.get(s.get(f"{{{R}}}id"), ("", ""))) for s in _xml(parts[libro], libro).iter(q("sheet"))]


def worksheets(data: bytes) -> list[str]:
    """Nombres de las pestañas de celdas, en orden (sin las hojas que son solo un gráfico)."""
    return [n for n, t, _ in _book(_read(data)[1])[1] if t == "worksheet"]


# ── celdas ──
class _Sheet:
    def __init__(self, root, tables: list[tuple[int, int, int, int]]):
        self.root, self.tables = root, tables
        self.data = root.find(q("sheetData"))
        if self.data is None:
            raise PatchError("la pestaña no tiene datos de celdas")
        self.rows: dict[int, object] = {}
        self.cells: dict[tuple[int, int], object] = {}
        r = 0
        for fila in self.data:                                           # «r» es opcional: sin él, la fila o la celda es la siguiente
            r = int(fila.get("r") or r + 1)
            self.rows[r] = fila
            c = 0
            for x in fila.iterfind(q("c")):
                c = split_ref(x.get("r"))[1] if x.get("r") else c + 1
                self.cells[(r, c)] = x
        self.merged = [_box(m.get("ref")) for m in root.iter(q("mergeCell"))]
        self.arrays = [_box(f.get("ref")) for f in self.data.iter(q("f")) if f.get("t") in ("array", "dataTable") and f.get("ref")]
        self.dropped: set[str] = set()                                   # celdas que tenían fórmula y ya no

    def _unshare(self, si: str) -> None:
        """Una fórmula compartida pasa a ser una por celda: así se puede cambiar una sin romper las demás."""
        from openpyxl.formula.translate import Translator
        grupo = [(k, x) for k, x in self.cells.items() if (f := x.find(q("f"))) is not None and f.get("t") == "shared" and f.get("si") == si]
        base = next(((k, x) for k, x in grupo if x.find(q("f")).text), None)
        if base is None:
            raise PatchError("el libro tiene una fórmula compartida sin su original")
        (r0, c0), texto = base[0], base[1].find(q("f")).text
        for (r, c), x in grupo:
            f = x.find(q("f"))
            f.text = Translator("=" + texto, origin=f"{_letters(c0)}{r0}").translate_formula(f"{_letters(c)}{r}")[1:]
            for a in ("t", "si", "ref"):
                f.attrib.pop(a, None)

    def _row(self, r: int):
        fila = self.rows.get(r)
        if fila is None:
            fila = etree.Element(q("row"), r=str(r))
            sig = min((k for k in self.rows if k > r), default=None)
            if sig is None:
                self.data.append(fila)
            else:
                self.rows[sig].addprevious(fila)
            self.rows[r] = fila
        return fila

    def _style(self, r: int, c: int) -> str | None:
        """Una celda nueva se viste como la de encima, su fila o su columna."""
        for k in range(r - 1, max(0, r - 4), -1):
            if (k, c) in self.cells:
                return self.cells[(k, c)].get("s")
        if (s := self.rows[r].get("s")) and self.rows[r].get("customFormat") in ("1", "true"):
            return s
        for col in self.root.iter(q("col")):
            if int(col.get("min")) <= c <= int(col.get("max")) and col.get("style"):
                return col.get("style")
        return None

    def set(self, r: int, c: int, v, cached=None) -> None:
        ref = f"{_letters(c)}{r}"
        if any(_in(b, r, c) and (r, c) != b[:2] for b in self.merged):
            raise PatchError(f"{ref} está dentro de una celda combinada: cambia la de arriba a la izquierda")
        if any(_in(b, r, c) for b in self.arrays):
            raise PatchError(f"{ref} es parte de una fórmula matricial: no se cambia suelta")
        if any(b[0] == r and b[1] <= c <= b[3] for b in self.tables):
            raise PatchError(f"{ref} es la cabecera de una tabla de Excel: cámbiala en Excel")
        x = self.cells.get((r, c))
        if x is None:
            if v in (None, ""):
                return
            fila = self._row(r)
            x = etree.Element(q("c"), r=ref)
            if (s := self._style(r, c)) is not None:
                x.set("s", s)
            sig = min((k[1] for k in self.cells if k[0] == r and k[1] > c), default=None)
            if sig is None:
                ult = max((k[1] for k in self.cells if k[0] == r), default=None)
                self.cells[(r, ult)].addnext(x) if ult else fila.insert(0, x)
            else:
                self.cells[(r, sig)].addprevious(x)
            fila.attrib.pop("spans", None)                               # es una pista de rendimiento y ya no vale
            self.cells[(r, c)] = x
        f = x.find(q("f"))
        if f is not None:
            if f.get("t") == "shared":
                self._unshare(f.get("si"))
            if not (isinstance(v, str) and v.startswith("=")):
                self.dropped.add(ref)
        for hijo in x.findall(q("f")) + x.findall(q("v")) + x.findall(q("is")):
            x.remove(hijo)
        for a in ("t", "cm", "vm"):
            x.attrib.pop(a, None)
        if v in (None, ""):
            return
        if isinstance(v, str) and v.startswith("="):
            nodo = etree.Element(q("f"))
            nodo.text = v[1:]
            x.insert(0, nodo)
            _value(x, cached)
            return
        if isinstance(v, str):
            v = v[1:] if v[:1] == "'" and v[1:2] in ("=", "+", "-", "@") else v
            x.set("t", "inlineStr")
            t = etree.SubElement(etree.Element(q("is")), q("t"))
            t.text = v
            if v != v.strip() or "\n" in v:
                t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
            x.insert(0, t.getparent())
            return
        _value(x, v)

    def finish(self) -> None:
        d = self.root.find(q("dimension"))
        usadas = [k for k, x in self.cells.items() if len(x)]
        if d is not None and usadas:
            f, c = [k[0] for k in usadas], [k[1] for k in usadas]
            a, b = f"{_letters(min(c))}{min(f)}", f"{_letters(max(c))}{max(f)}"
            d.set("ref", a if a == b else f"{a}:{b}")


def serial(d: dt.date) -> int:
    return (d - dt.date(1899, 12, 30)).days


def _value(x, v) -> None:
    """Valor (o último resultado conocido de la fórmula) en `<v>`."""
    for viejo in x.findall(q("v")):
        x.remove(viejo)
    x.attrib.pop("t", None)
    if v is None or (isinstance(v, float) and not math.isfinite(v)):
        return
    if isinstance(v, bool):
        tipo, txt = "b", str(int(v))
    elif isinstance(v, dt.date):
        tipo, txt = None, str(serial(v))
    elif isinstance(v, (int, float)):
        tipo, txt = None, repr(v)
    else:
        tipo, txt = ("e" if v in ERRORS else "str"), str(v)
    if tipo:
        x.set("t", tipo)
    nodo = etree.Element(q("v"))
    nodo.text = txt
    f = x.find(q("f"))
    f.addnext(nodo) if f is not None else x.insert(0, nodo)


def _tables(parts: dict, ruta: str) -> list[tuple[int, int, int, int]]:
    out = []
    for t, p in _rels(parts, ruta).values():
        if t == "table" and p in parts:
            tabla = _xml(parts[p], p)
            if tabla.get("headerRowCount", "1") != "0":
                out.append(_box(tabla.get("ref")))
    return out


def _recalc(root) -> None:
    pr = root.find(q("calcPr"))
    if pr is None:
        pr = etree.Element(q("calcPr"))
        antes = [x for t in ("definedNames", "externalReferences", "functionGroups", "sheets") for x in root.findall(q(t))]
        antes[0].addnext(pr)
    pr.set("fullCalcOnLoad", "1")


def patch(data: bytes, edits: dict[int, dict[str, object]], results: dict[int, dict[str, object]] | None = None, *, recalc: bool = True) -> bytes:
    """Libro con `edits` ({pestaña: {«B3»: valor o «=fórmula»}}) aplicados. `results` son resultados de fórmulas ya calculados: quien no
    recalcula (vista previa del sistema, lectores de datos) ve la cifra buena. Las demás partes salen idénticas byte a byte."""
    infos, parts = _read(data)
    libro, hojas = _book(parts)
    hojas = [(n, p) for n, t, p in hojas if t == "worksheet"]
    nuevas: dict[str, bytes] = {}
    caidas: dict[str, set[str]] = {}
    for i in sorted({*edits, *(results or {})}):
        if not 0 <= i < len(hojas):
            raise PatchError(f"no existe la pestaña {i + 1}")
        nombre, ruta = hojas[i]
        cambios, vals = edits.get(i) or {}, (results or {}).get(i) or {}
        root = _xml(parts[ruta], ruta)
        h = _Sheet(root, _tables(parts, ruta) if cambios else [])
        for ref, v in cambios.items():
            try:
                h.set(*split_ref(ref), v, vals.get(ref))
            except PatchError as exc:
                raise PatchError(f"«{nombre}»: {exc}") from exc
        for ref, v in vals.items():
            x = h.cells.get(split_ref(ref))
            if ref not in cambios and x is not None and x.find(q("f")) is not None:
                _value(x, v)
        if cambios:
            h.finish()
        nuevas[ruta] = _dump(root)
        if h.dropped:
            caidas[nombre] = h.dropped
    root = _xml(parts[libro], libro)
    if recalc and any(edits.values()):
        _recalc(root)
        nuevas[libro] = _dump(root)
    cadena = next((p for t, p in _rels(parts, libro).values() if t == "calcChain"), None)
    if caidas and cadena in parts:
        ids = {s.get("sheetId"): s.get("name") for s in root.iter(q("sheet"))}
        cc, actual = _xml(parts[cadena], cadena), None
        for c in list(cc):
            actual = c.get("i") or actual                                 # «i» se hereda de la entrada anterior
            c.set("i", actual or "1")
            if c.get("r") in caidas.get(ids.get(actual), ()):
                cc.remove(c)
        if len(cc):
            nuevas[cadena] = _dump(cc)
        else:                                                             # una cadena vacía no es válida: fuera, con su relación y su tipo
            nuevas[cadena] = b""
            d, b = posixpath.split(libro)
            for p, attr in ((f"{d}/_rels/{b}.rels", "Target"), ("[Content_Types].xml", "PartName")):
                x = _xml(parts[p], p)
                for e in [e for e in x if (e.get(attr) or "").endswith("calcChain.xml")]:
                    x.remove(e)
                nuevas[p] = _dump(x)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for info in infos:
            cuerpo = nuevas.get(info.filename, parts[info.filename])
            if info.filename == cadena and nuevas.get(cadena) == b"":
                continue
            z.writestr(info, cuerpo, compress_type=info.compress_type)
    return buf.getvalue()


# ── validador ──
def problems(data: bytes, *, allow: frozenset[tuple[str, str]] = frozenset()) -> list[str]:
    """Lo que Excel enseñaría como error o «reparar». `allow` = {(pestaña, celda)} que ya fallaban en el original."""
    try:
        _, parts = _read(data)
        _, hojas = _book(parts)
    except PatchError as exc:
        return [str(exc)]
    out = []
    for p in parts:
        if p.endswith(".rels"):
            d, b = posixpath.split(p)
            duena = posixpath.join(posixpath.dirname(d), b[:-5])
            try:
                out += [f"{duena or 'el libro'}: falta {t}" for _, t in _rels(parts, duena).values() if t not in parts and t.split("#")[0] not in ("", ".") and "#" not in t]
            except PatchError as exc:
                out.append(str(exc))
    nombres = {n for n, _, _ in hojas}
    for nombre, tipo, ruta in hojas:
        if tipo != "worksheet" or ruta not in parts:
            continue
        try:
            h = _Sheet(_xml(parts[ruta], ruta), [])
        except PatchError as exc:
            out.append(f"«{nombre}»: {exc}")
            continue
        orden = [split_ref(x.get("r")) for x in h.data.iter(q("c")) if x.get("r")]
        if orden != sorted(set(orden)):
            out.append(f"«{nombre}»: celdas repetidas o desordenadas")
        for (r, c), x in h.cells.items():
            ref, f, v = f"{_letters(c)}{r}", x.findtext(q("f")) or "", x.findtext(q("v")) or ""
            if (nombre, ref) in allow:
                continue
            malo = next((e for e in ERRORS if e in f), None) or (v if x.get("t") == "e" else None)
            if malo:
                out.append(f"«{nombre}»!{ref}: {malo}")
            for m in re.finditer(r"(?:'((?:[^']|'')+)'|([A-Za-z_À-ÿ][\w.À-ÿ]*))!", re.sub(r'"[^"]*"', "", f)):
                hoja = (m.group(1) or m.group(2)).replace("''", "'")
                if "[" not in hoja and ":" not in hoja and hoja not in nombres and hoja.casefold() not in {n.casefold() for n in nombres}:
                    out.append(f"«{nombre}»!{ref}: usa la pestaña «{hoja}», que no existe")
    return out


def errors_in(data: bytes) -> frozenset[tuple[str, str]]:
    """Celdas que ya dan error en un archivo: no se culpa al cambio de lo que ya estaba mal."""
    return frozenset((m.group(1), m.group(2)) for p in problems(data) if (m := re.match(r"«(.+)»!([A-Z]+\d+): ", p)))
