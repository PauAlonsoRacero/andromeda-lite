"""xlsx_rows.py — meter o quitar filas y columnas en un .xlsx ajeno sin reescribirlo ni dejar un solo #REF!.

Se corrige todo lo que apunta a la pestaña: fórmulas de cualquier hoja, nombres, gráficos, combinadas, formatos condicionales, validaciones,
filtros, tablas, dibujos y comentarios. Si al quitar algo una fórmula se quedaría sin dato, no se quita: se dice qué celda lo usa."""
from __future__ import annotations

import copy
import io
import posixpath
import re
import zipfile

from lxml import etree

from app.environments import xlsx_patch as X
from app.environments.xlsx_patch import PatchError, q

_CELDA = re.compile(r"^(\$?)([A-Z]{1,3})(\$?)(\d{1,7})$")
_FILA = re.compile(r"^(\$?)(\d{1,7})$")
_COL = re.compile(r"^(\$?)([A-Z]{1,3})$")
_XDR = "{http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing}"
_CHART_F = "{http://schemas.openxmlformats.org/drawingml/2006/chart}f"
MAX_N = 1000


class _Roto(Exception):
    pass


def _mueve(i: int, j: int, at: int, n: int, *, crece: bool = False) -> tuple[int, int]:
    """El tramo [i, j] tras meter `n` en `at` (o quitar −n desde `at`). `_Roto` si desaparece entero."""
    if n > 0:
        return (i + n if i >= at else i), (j + n if j >= at or (crece and i < j == at - 1) else j)
    fin = at - n                                                                 # primera que queda detrás del corte
    if i >= at and j < fin:
        raise _Roto
    return (i if i < at else at if i < fin else i + n), (j if j < at else at - 1 if j < fin else j + n)


def _ref(s: str, eje: str, at: int, n: int, *, crece: bool = False) -> str:
    """Una referencia sin hoja: «A1», «$A$1:B9», «3:5» o «A:C»."""
    a, _, b = s.partition(":")
    ms = [(_CELDA.match(p), _FILA.match(p), _COL.match(p)) for p in ([a, b] if b else [a])]
    if any(not any(m) for m in ms):
        return s
    num = lambda m: int(m[0][4]) if eje == "row" and m[0] else int(m[1][2]) if eje == "row" and m[1] else X.col_index(m[0][2]) if eje == "col" and m[0] else X.col_index(m[2][2]) if eje == "col" and m[2] else None      # noqa: E731
    i, j = num(ms[0]), num(ms[-1])
    if i is None or j is None:
        return s
    i, j = _mueve(i, j, at, n, crece=crece)

    def pon(m, v):
        if eje == "row":
            return f"{m[0][1]}{m[0][2]}{m[0][3]}{v}" if m[0] else f"{m[1][1]}{v}"
        return f"{m[0][1]}{X._letters(v)}{m[0][3]}{m[0][4]}" if m[0] else f"{m[2][1]}{X._letters(v)}"      # noqa: SLF001
    return pon(ms[0], i) + (":" + pon(ms[1], j) if b else "")


def shift_formula(f: str, hoja: str, propia: bool, eje: str, at: int, n: int, *, fila: int | None = None) -> str:
    """La fórmula (sin «=») con sus referencias a `hoja` corregidas. `propia` = está escrita en esa pestaña. Una suma pegada a su total crece."""
    from openpyxl.formula import Tokenizer
    from openpyxl.formula.tokenizer import Token
    try:
        t = Tokenizer("=" + f)
    except Exception:                                                            # noqa: BLE001 — fórmula que no entendemos: se deja igual
        return f
    for k in t.items:
        if k.type != Token.OPERAND or k.subtype != Token.RANGE:
            continue
        pre, sep, ref = k.value.rpartition("!")
        nombre = pre.strip("'").replace("''", "'")
        if (sep and nombre.casefold() != hoja.casefold()) or (not sep and not propia) or "[" in k.value:
            continue
        k.value = pre + sep + _ref(ref, eje, at, n, crece=propia and fila == at)
    return "".join(k.value for k in t.items)


def _sqref(s: str, eje: str, at: int, n: int) -> str:
    out = []
    for r in (s or "").split():
        try:
            out.append(_ref(r, eje, at, n))
        except _Roto:
            continue
    return " ".join(out)


def _sin_cadena(parts: dict[str, bytes], libro: str) -> None:
    """La cadena de cálculo es una pista que Excel rehace sola: vieja sería un error."""
    cad = next((p for t, p in X._rels(parts, libro).values() if t == "calcChain"), None)      # noqa: SLF001
    if cad:
        parts.pop(cad, None)
        d, b = posixpath.split(libro)
        for p, attr in ((f"{d}/_rels/{b}.rels", "Target"), ("[Content_Types].xml", "PartName")):
            r = X._xml(parts[p], p)                                              # noqa: SLF001
            for e in [e for e in r if (e.get(attr) or "").endswith("calcChain.xml")]:
                r.remove(e)
            parts[p] = X._dump(r)                                                # noqa: SLF001


def change(data: bytes, hoja: int, eje: str, at: int, n: int) -> bytes:
    """Mete `n` filas o columnas vacías delante de `at` (base 1), con el formato de sus vecinas; si `n` es negativo, las quita."""
    if eje not in ("row", "col") or not n or abs(n) > MAX_N or at < 1:
        raise PatchError(f"no se pueden cambiar {n} filas o columnas en {at}")
    infos, parts = X._read(data)                                                 # noqa: SLF001
    libro, todas = X._book(parts)                                                # noqa: SLF001
    hojas = [(nm, p) for nm, t, p in todas if t == "worksheet"]
    if not 0 <= hoja < len(hojas):
        raise PatchError(f"no existe la pestaña {hoja + 1}")
    nombre, ruta = hojas[hoja]
    rel = X._rels(parts, ruta)                                                   # noqa: SLF001
    if any(t == "pivotTable" for t, _ in rel.values()):
        raise PatchError(f"«{nombre}» tiene una tabla dinámica: cambia sus filas en Excel")
    rotas: list[str] = []

    def arregla(texto: str, propia: bool, donde: str, fila: int | None = None) -> str:
        try:
            return shift_formula(texto, nombre, propia, eje, at, n, fila=fila)
        except _Roto:
            rotas.append(donde)
            return texto

    for nm, p in hojas:
        root = X._xml(parts[p], p)                                               # noqa: SLF001
        h = X._Sheet(root, [])                                                   # noqa: SLF001
        propia = p == ruta
        for si in {f.get("si") for f in h.data.iter(q("f")) if f.get("t") == "shared"}:
            h._unshare(si)                                                       # noqa: SLF001
        for (r, c), x in h.cells.items():
            f = x.find(q("f"))
            i = r if eje == "row" else c
            if f is None or (propia and n < 0 and at <= i < at - n):
                continue
            if f.text:
                f.text = arregla(f.text, propia, f"«{nm}»!{X._letters(c)}{r}", i if propia else None)      # noqa: SLF001
            if propia and f.get("ref"):
                a, b = X._box(f.get("ref"))[0 if eje == "row" else 1], X._box(f.get("ref"))[2 if eje == "row" else 3]      # noqa: SLF001
                if a < at <= b or (n < 0 and a < at - n <= b):
                    raise PatchError(f"{f.get('ref')} es una fórmula matricial: no se parte")
                f.set("ref", _ref(f.get("ref"), eje, at, n))
        for e in root.iter():
            if not isinstance(e.tag, str):
                continue
            tag = etree.QName(e).localname
            if tag in ("formula", "formula1", "formula2") and e.text or tag == "f" and e.tag != q("f") and e.text:
                e.text = arregla(e.text, propia, f"«{nm}» (formato o validación)")
        if propia:
            _celdas(root, h, eje, at, n)
            _adornos(root, eje, at, n)
        parts[p] = X._dump(root)                                                 # noqa: SLF001
    wb = X._xml(parts[libro], libro)                                             # noqa: SLF001
    for d in wb.iter(q("definedName")):
        if d.text:
            d.text = arregla(d.text, False, f"el nombre «{d.get('name')}»")
    X._recalc(wb)                                                                # noqa: SLF001
    parts[libro] = X._dump(wb)                                                   # noqa: SLF001
    for p in [p for p in parts if re.match(r"^xl/charts/chart[^/]*\.xml$", p)]:
        r = X._xml(parts[p], p)                                                  # noqa: SLF001
        for f in r.iter(_CHART_F):
            if f.text:
                f.text = arregla(f.text, False, "un gráfico")
        parts[p] = X._dump(r)                                                    # noqa: SLF001
    if rotas:
        raise PatchError("no se puede quitar: lo usan " + ", ".join(dict.fromkeys(rotas[:8])) + ". Cambia antes esas fórmulas")
    for t, p in rel.values():
        if p not in parts:
            continue
        if t == "table":
            r = X._xml(parts[p], p)                                              # noqa: SLF001
            b = X._box(r.get("ref"))                                             # noqa: SLF001
            if eje == "col" and (b[1] < at <= b[3] or (n < 0 and at <= b[3] and at - n > b[1])):
                raise PatchError(f"la tabla «{r.get('displayName')}» ocupa esas columnas: cámbialas en Excel")
            if eje == "row" and n < 0 and at <= b[0] < at - n:
                raise PatchError(f"ahí está la cabecera de la tabla «{r.get('displayName')}»")
            for e in [r, *r.iter(q("autoFilter"))]:
                e.set("ref", _ref(e.get("ref"), eje, at, n))
            parts[p] = X._dump(r)                                                # noqa: SLF001
        elif t == "comments":
            r = X._xml(parts[p], p)                                              # noqa: SLF001
            for e in list(r.iter(q("comment"))):
                s = _sqref(e.get("ref"), eje, at, n)
                e.set("ref", s) if s else e.getparent().remove(e)
            parts[p] = X._dump(r)                                                # noqa: SLF001
        elif t == "vmlDrawing":
            tag = b"Row" if eje == "row" else b"Column"
            parts[p] = re.sub(rb"(<x:%s>)(\d+)(</x:%s>)" % (tag, tag), lambda m: m[1] + str(max(0, int(m[2]) + (n if int(m[2]) + 1 >= at else 0))).encode() + m[3], parts[p])
        elif t == "drawing":
            r = X._xml(parts[p], p)                                              # noqa: SLF001
            for e in r.iter(_XDR + eje):
                v = int(e.text or 0) + 1
                e.text = str((v + n if v >= at else v) - 1 if n > 0 else (v if v < at else max(at, v + n)) - 1)
            parts[p] = X._dump(r)                                                # noqa: SLF001
    _sin_cadena(parts, libro)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for info in infos:
            if info.filename in parts:
                z.writestr(info, parts[info.filename], compress_type=info.compress_type)
    return buf.getvalue()


def _celdas(root, h, eje: str, at: int, n: int) -> None:
    for (r, c), x in list(h.cells.items()):
        i = r if eje == "row" else c
        if n < 0 and at <= i < at - n:
            x.getparent().remove(x)
            continue
        i2 = i + n if i >= at else i
        x.set("r", f"{X._letters(c)}{i2}" if eje == "row" else f"{X._letters(i2)}{r}")      # noqa: SLF001
    if eje == "col":
        for fila in h.rows.values():
            fila.attrib.pop("spans", None)
        cols = root.find(q("cols"))
        for col in list(cols) if cols is not None else []:
            try:
                a, b = _mueve(int(col.get("min")), int(col.get("max")), at, n)
                col.set("min", str(a))
                col.set("max", str(b))
            except _Roto:
                cols.remove(col)
        if cols is not None and not len(cols):
            root.remove(cols)
        if n > 0:                                                                # el formato de la columna vecina
            vecina = at if any(k[1] == at for k in h.cells) else at - 1
            for (r, c), x in h.cells.items():
                if c == vecina and x.get("s"):
                    fila = x.getparent()
                    for k in range(n):
                        fila.append(etree.Element(q("c"), r=f"{X._letters(at + k)}{r}", s=x.get("s")))      # noqa: SLF001
                    fila[:] = sorted(fila, key=lambda e: X.split_ref(e.get("r"))[1] if e.get("r") else 99999)
        return
    modelo = h.rows.get(at) if at in h.rows else h.rows.get(at - 1)
    molde = copy.deepcopy(modelo) if modelo is not None and n > 0 else None
    sitio = next((h.rows[r] for r in sorted(h.rows) if r >= at), None)
    for r, fila in list(h.rows.items()):
        if n < 0 and at <= r < at - n:
            h.data.remove(fila)
        else:
            fila.set("r", str(r + n if r >= at else r))
    if molde is not None:
        for k in range(n):
            f = copy.deepcopy(molde)
            f.set("r", str(at + k))
            for x in list(f):
                if x.tag != q("c") or not x.get("s"):
                    f.remove(x)
                    continue
                for y in list(x):
                    x.remove(y)
                x.attrib.pop("t", None)
                x.set("r", f"{X._letters(X.split_ref(x.get('r'))[1])}{at + k}")   # noqa: SLF001
            sitio.addprevious(f) if sitio is not None else h.data.append(f)


def _adornos(root, eje: str, at: int, n: int) -> None:
    for tag, attrs in (("mergeCell", ("ref",)), ("conditionalFormatting", ("sqref",)), ("dataValidation", ("sqref",)), ("autoFilter", ("ref",)), ("hyperlink", ("ref",)),
                       ("selection", ("sqref", "activeCell")), ("ignoredError", ("sqref",)), ("protectedRange", ("sqref",)), ("dimension", ("ref",)), ("sortState", ("ref",)), ("sortCondition", ("ref",))):
        for e in list(root.iter(q(tag))):
            for a in attrs:
                if e.get(a) is None:
                    continue
                s = _sqref(e.get(a), eje, at, n)
                if s:
                    e.set(a, s)
                elif tag in ("selection", "dimension"):
                    e.set(a, "A1")
                elif e.getparent() is not None:
                    e.getparent().remove(e)
    for tag in ("mergeCells", "dataValidations", "hyperlinks", "ignoredErrors", "protectedRanges"):
        for e in list(root.iter(q(tag))):
            if not len(e):
                e.getparent().remove(e)
            elif e.get("count"):
                e.set("count", str(len(e)))
    for m in list(root.iter(q("mergeCell"))):
        a, _, b = m.get("ref").partition(":")
        if a == (b or a):
            padre = m.getparent()
            padre.remove(m)
            if not len(padre):
                padre.getparent().remove(padre)
    for e in root.iter():
        if isinstance(e.tag, str) and etree.QName(e).localname == "sqref" and e.text:       # formatos nuevos de Excel (x14)
            e.text = _sqref(e.text, eje, at, n) or "A1"
    for br in root.iter(q("rowBreaks" if eje == "row" else "colBreaks")):
        for b in br:
            if int(b.get("id") or 0) >= at:
                b.set("id", str(max(1, int(b.get("id")) + n)))
