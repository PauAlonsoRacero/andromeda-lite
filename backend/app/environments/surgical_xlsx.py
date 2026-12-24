"""surgical_xlsx.py — la parte de Excel de `surgical_editor`: celdas, rangos, filas y columnas de un libro que ya existe."""
from __future__ import annotations

import io
import re

from app.environments import xlsx_patch as X
from app.environments import xlsx_rows


class EditError(ValueError):
    pass


_X = re.compile(r"^(?:(?:'((?:[^']|'')+)'|([^!]+))!)?\s*(\$?[A-Za-z]{1,3}\$?\d+(?::\$?[A-Za-z]{1,3}\$?\d+)?|\d+(?::\d+)?|[A-Za-z]{1,3}(?::[A-Za-z]{1,3})?)$")


class XlsxEditor:
    def __init__(self, data: bytes):
        self.data, self.hojas = data, X.worksheets(data)
        self.edits: dict[int, dict[str, object]] = {}

    def outline(self) -> list[dict]:
        from openpyxl import load_workbook
        wb, out = load_workbook(io.BytesIO(self.data)), []
        for ws in wb.worksheets:
            out.append({"id": ws.title, "kind": "sheet", "size": ws.dimensions, "charts": len(ws._charts)})      # noqa: SLF001
            for r in ws.iter_rows(max_row=min(ws.max_row, 60), max_col=min(ws.max_column, 26)):
                vals = [f"{c.coordinate}={str(c.value)[:60]}" for c in r if c.value is not None]
                if vals:
                    out.append({"id": f"{ws.title}!{r[0].row}", "kind": "row", "text": " | ".join(vals)[:600]})
        return out

    def _vuelca(self) -> None:
        if self.edits:
            self.data, self.edits = X.patch(self.data, self.edits), {}

    def donde(self, t) -> tuple[int, str]:
        m = _X.match(str(t or "").strip())
        if not m:
            raise EditError(f"«{t}» no es una celda, un rango, una fila o una columna (Hoja!B3, Hoja!5, Hoja!C)")
        h = (m[1] or m[2] or self.hojas[0]).replace("''", "'").strip()
        i = next((i for i, n in enumerate(self.hojas) if n.casefold() == h.casefold()), None)
        if i is None:
            raise EditError(f"no hay ninguna pestaña «{h}»: hay {', '.join(self.hojas)}")
        return i, m[3].replace("$", "").upper()

    def run(self, op: dict) -> str:
        o = op["op"]
        if o == "find_replace":
            return self._busca(op)
        i, ref = self.donde(op.get("target"))
        filas, cols = re.fullmatch(r"(\d+)(?::(\d+))?", ref), re.fullmatch(r"([A-Z]+)(?::([A-Z]+))?", ref)
        if o == "replace" or (o == "delete" and not filas and not cols):
            if filas or cols:
                raise EditError("para cambiar valores da una celda o un rango (Hoja!A5:C5)")
            r1, c1, r2, c2 = X._box(ref)                                         # noqa: SLF001
            v = None if o == "delete" else op.get("rows") or ([op["cells"]] if op.get("cells") else op.get("value", op.get("text")))
            if (r2 - r1 + 1) * (c2 - c1 + 1) > 20_000:
                raise EditError("demasiadas celdas de una vez")
            if isinstance(v, list):
                celdas = {(r1 + a, c1 + b): w for a, f in enumerate(v) for b, w in enumerate(f if isinstance(f, list) else [f])}
                if ":" in ref and any(r > r2 or c > c2 for r, c in celdas):
                    raise EditError(f"los datos no caben en {ref}")
            else:
                celdas = {(r, c): v for r in range(r1, r2 + 1) for c in range(c1, c2 + 1)}
                if isinstance(v, str) and v.startswith("=") and len(celdas) > 1:  # una fórmula para un rango se ajusta en cada celda, como al arrastrar
                    from openpyxl.formula.translate import Translator
                    base = f"{X._letters(c1)}{r1}"                               # noqa: SLF001
                    celdas = {(r, c): Translator(v, origin=base).translate_formula(f"{X._letters(c)}{r}") for r, c in celdas}      # noqa: SLF001
            for (r, c), w in celdas.items():
                self.edits.setdefault(i, {})[f"{X._letters(c)}{r}"] = _valor(w)   # noqa: SLF001
            return f"{self.hojas[i]}!{ref} {'vaciado' if o == 'delete' else 'cambiado'}"
        if o in ("delete", "insert_after", "insert_before"):
            if not filas and not cols:
                r1, _, r2, _ = X._box(ref)                                       # noqa: SLF001
                filas = re.fullmatch(r"(\d+)(?::(\d+))?", f"{r1}:{r2}")
            m, eje = (filas, "row") if filas else (cols, "col")
            a, b = [int(v) if eje == "row" else X.col_index(v) for v in (m[1], m[2] or m[1])]
            self._vuelca()
            if o == "delete":
                self.data = xlsx_rows.change(self.data, i, eje, a, a - b - 1)
                return f"{b - a + 1} {'filas' if eje == 'row' else 'columnas'} quitadas en {self.hojas[i]}"
            datos = op.get("rows") or ([op["cells"]] if op.get("cells") else [])
            n = len(datos) or int(op.get("count") or 1)
            at = b + 1 if o == "insert_after" else a
            self.data = xlsx_rows.change(self.data, i, eje, at, n)
            for k, f in enumerate(datos):
                for j, w in enumerate(f if isinstance(f, list) else [f]):
                    r, c = (at + k, j + 1) if eje == "row" else (j + 1, at + k)
                    self.edits.setdefault(i, {})[f"{X._letters(c)}{r}"] = _valor(w)      # noqa: SLF001
            return f"{n} {'filas' if eje == 'row' else 'columnas'} nuevas en {self.hojas[i]}"
        raise EditError(f"en una hoja no se puede «{o}»")

    def _busca(self, op: dict) -> str:
        from openpyxl import load_workbook
        f = str(op.get("find") or "")
        solo = None
        if op.get("target"):
            solo = next((n for n in self.hojas if n.casefold() == str(op["target"]).strip("!'").casefold()), None)
            if solo is None:
                raise EditError(f"no hay ninguna pestaña «{op['target']}»")
        self._vuelca()
        n = 0
        for ws in load_workbook(io.BytesIO(self.data)).worksheets if f else ():
            for fila in ws.iter_rows() if solo in (None, ws.title) else ():
                for c in fila:
                    if isinstance(c.value, str) and not c.value.startswith("=") and f in c.value:
                        self.edits.setdefault(self.hojas.index(ws.title), {})[c.coordinate] = c.value.replace(f, str(op.get("text", "")))
                        n += 1
        if not n:
            raise EditError(f"no encuentro «{f[:60]}» en los textos (las fórmulas se cambian con replace)")
        return f"{n} celdas cambiadas"

    def save(self) -> bytes:
        self._vuelca()
        return self.data


def _valor(v):
    """Un número escrito como texto («1.234,50», «12») entra como número: si no, las sumas no lo verían."""
    if not isinstance(v, str) or v.startswith(("=", "'")):
        return v if isinstance(v, (int, float, str, bool)) or v is None else str(v)
    s = v.strip()
    if re.fullmatch(r"-?(?:0|[1-9]\d{0,14})(?:\.\d+)?", s):
        if re.fullmatch(r"-?[1-9]\d{0,2}\.\d{3}", s):
            return v                                                             # «1.500» puede ser mil quinientos o uno y medio: no se adivina
        return float(s) if "." in s else int(s)
    if re.fullmatch(r"-?[1-9]\d{0,2}(?:\.\d{3})*,\d+|-?\d+,\d+", s):
        return float(s.replace(".", "").replace(",", "."))
    return v
