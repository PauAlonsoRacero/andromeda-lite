"""importers/sheets.py — ART2-013: csv/tsv/xlsx → contenido de «Hoja» (v1 para csv, v2 para xlsx) + informe. Sin ejecutar nada.

xlsx: antes de abrir con openpyxl se inspecciona el zip (límites, XXE, macros, enlaces, objetos). openpyxl se usa en modo `read_only`,
`keep_links=False`, sin VBA: lee valores y fórmulas como TEXTO. Una fórmula solo se conserva si el motor de la hoja la soporta
(lista cerrada, sin referencias a otros libros); si no, se guarda el valor en caché y se informa. Texto que empieza por «=» se guarda como «'=…».
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import math
import re

from app.artifacts import sheet_engine as E
from app.artifacts.importers import common as C
from app.artifacts.importers.common import ImportRejected, Report

MAX_COLS, MAX_ROWS, MAX_CELL, MAX_SHEETS = E.MAX_COLS, E.MAX_ROWS, E.MAX_CELL, E.MAX_SHEETS
_NUM = re.compile(r"^-?(0|[1-9]\d{0,14})(\.\d{1,12})?$")


def _val_text(s: str, rep: Report, where: str, names=None):
    """Texto de celda (csv o xlsx de tipo cadena) → valor de la hoja."""
    s = C.clean_text(s)
    if len(s) > MAX_CELL:
        rep.warn("truncated", where, f"celda de {len(s)} caracteres recortada a {MAX_CELL}")
        s = s[:MAX_CELL]
    if s.startswith("="):
        if E.formula_supported(s, names):
            return E.canonical(s)
        rep.drop("unsupported_formula", where, f"{s[:120]} → texto literal")
        return "'" + s[:MAX_CELL - 1]
    return s


def _build(rows: list[list], rep: Report, where: str):
    """Recorta a lo usado y a los límites; devuelve (filas rectangulares, nº de columnas)."""
    over_r = any(x not in (None, "") for r in rows[MAX_ROWS:] for x in r)
    over_c = any(x not in (None, "") for r in rows for x in r[MAX_COLS:])
    if over_r or over_c:
        rep.warn("truncated", where, f"se importan como mucho {MAX_ROWS} filas y {MAX_COLS} columnas (A–Z); lo demás se descarta")
    rows = [r[:MAX_COLS] for r in rows[:MAX_ROWS]]
    while rows and all(x in (None, "") for x in rows[-1]):
        rows.pop()
    ncols = max([len(r) for r in rows] + [1])
    while ncols > 1 and all((len(r) < ncols or r[ncols - 1] in (None, "")) for r in rows):
        ncols -= 1
    rows = [list(r[:ncols]) + [""] * (ncols - len(r[:ncols])) for r in rows] or [[""] * ncols]
    return rows, ncols


# ───────────────────────────── csv / tsv ─────────────────────────────
def import_csv(data: bytes, name: str, rep: Report) -> dict:
    if len(data) > C.MAX_CSV_BYTES:
        raise ImportRejected("too_large", f"el CSV pesa {len(data) // 1024} KiB (máximo {C.MAX_CSV_BYTES // 1024 // 1024} MiB)")
    if b"\x00" in data[:4096]:
        raise ImportRejected("binary", "el archivo parece binario, no un CSV")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252", errors="replace")
        rep.warn("encoding", name, "no era UTF-8: se leyó como Windows-1252")
    first = text.split("\n", 1)[0]
    delim = "\t" if name.lower().endswith(".tsv") else max([",", ";", "\t"], key=lambda d: first.count(d))
    csv.field_size_limit(1_000_000)
    rows: list[list] = []
    try:
        for i, rec in enumerate(csv.reader(io.StringIO(text), delimiter=delim)):
            if i > MAX_ROWS + 1:
                break
            row = []
            for j, cell in enumerate(rec[:MAX_COLS + 1]):
                w = f"{E.col_name(min(j, 25))}{i + 1}"
                c = cell.strip()
                if _NUM.match(c) and not (len(c) > 1 and c[0] == "0" and "." not in c):
                    row.append(float(c) if "." in c else int(c))
                else:
                    row.append(_val_text(cell, rep, w))
            rows.append(row)
    except csv.Error as exc:
        raise ImportRejected("corrupt", f"CSV no válido: {exc}") from exc
    rows, n = _build(rows, rep, name)
    rep.stats = {"sheets": 1, "rows": len(rows), "columns": n}
    return {"columns": n, "rows": rows}


# ───────────────────────────── xlsx ─────────────────────────────
def _convert(v, rep: Report, where: str, names, flags: dict):
    if v is None:
        return ""
    if isinstance(v, bool):
        flags["bool"] = True
        return v
    if isinstance(v, (int, float)):
        return v if math.isfinite(v) else ""
    if isinstance(v, dt.datetime):
        if v.time() == dt.time(0):
            flags["date"] = True
            return v.date().isoformat()
        rep.warn("datetime_as_text", where, "fecha con hora: se importa como texto")
        return v.isoformat(sep=" ")
    if isinstance(v, dt.date):
        flags["date"] = True
        return v.isoformat()
    if isinstance(v, (dt.time, dt.timedelta)):
        return str(v)
    if isinstance(v, str):
        return _val_text(v, rep, where, names)
    rep.drop("unsupported_value", where, type(v).__name__)
    return ""


def import_xlsx(data: bytes, name: str, rep: Report) -> dict:
    zf = C.open_zip(data)
    C.scan_ooxml(zf, rep)
    if not any(n == "xl/workbook.xml" for n in zf.namelist()):
        raise ImportRejected("corrupt", "no es un libro de Excel (falta xl/workbook.xml)")
    from openpyxl import load_workbook
    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=False, keep_vba=False, keep_links=False)
        cache_wb = None
        names_all = list(wb.sheetnames)
        used: list[str] = []
        sheets = []
        flags_all: list[dict] = []
        if wb.chartsheets:
            rep.drop("chart", "chartsheet", f"{len(wb.chartsheets)} hojas de gráfico no se importan")
        for ws in wb.worksheets:
            if len(sheets) >= MAX_SHEETS:
                rep.warn("truncated", ws.title, f"solo se importan {MAX_SHEETS} pestañas; «{ws.title}» y siguientes se descartan")
                break
            if getattr(ws, "sheet_state", "visible") != "visible":
                rep.warn("hidden_sheet", ws.title, "pestaña oculta: se importa visible")
            nm = re.sub(r"[\[\]:*?/\\]", "-", C.clean_text(ws.title)).strip().strip("'")[:31] or f"Hoja{len(sheets) + 1}"
            base, k = nm, 2
            while nm.casefold() in {u.casefold() for u in used}:
                nm = f"{base[:28]}-{k}"
                k += 1
            if nm != ws.title:
                rep.warn("renamed_sheet", ws.title, f"pestaña renombrada a «{nm}»")
            used.append(nm)
            flags: dict = {}
            grid: list[list] = []
            formulas: list[tuple[int, int, str]] = []
            try:
                for ri, row in enumerate(ws.iter_rows(min_row=1, max_row=MAX_ROWS + 1, max_col=MAX_COLS + 1)):
                    out = []
                    for ci, cell in enumerate(row):
                        v = getattr(cell, "value", None)
                        w = f"{nm}!{E.col_name(min(ci, 25))}{ri + 1}"
                        if isinstance(v, str) and getattr(cell, "data_type", "") == "f":
                            formulas.append((ri, ci, v))
                            out.append("")
                        elif v is not None and not isinstance(v, (str, int, float, bool, dt.date, dt.time, dt.timedelta)):
                            rep.drop("array_formula", w, "fórmula matricial/tabla de datos: se usa el valor en caché")
                            formulas.append((ri, ci, ""))
                            out.append("")
                        else:
                            out.append(_convert(v, rep, w, used_final(used, names_all), flags))
                    grid.append(out)
            except ImportRejected:
                raise
            except Exception as exc:
                raise ImportRejected("corrupt", f"no se pudo leer la pestaña «{ws.title}»: {exc}") from exc
            cache_vals = None
            for ri, ci, f in formulas:
                w = f"{nm}!{E.col_name(min(ci, 25))}{ri + 1}"
                canon = E.canonical(f) if f and E.formula_supported(f, names_all) else None
                if canon and len(canon) <= MAX_CELL and ri < MAX_ROWS and ci < MAX_COLS:
                    grid[ri][ci] = canon
                    continue
                if f:
                    rep.drop("unsupported_formula", w, f"{f[:120]} → valor en caché (o texto literal si no hay)")
                if cache_vals is None:
                    cache_wb = cache_wb or load_workbook(io.BytesIO(data), read_only=True, data_only=True, keep_vba=False, keep_links=False)
                    cache_vals = [[c.value for c in r] for r in cache_wb[ws.title].iter_rows(min_row=1, max_row=MAX_ROWS + 1, max_col=MAX_COLS + 1)]
                try:
                    cv = cache_vals[ri][ci]
                except IndexError:
                    cv = None
                grid[ri][ci] = _convert(cv, rep, w, used_final(used, names_all), flags)
                if grid[ri][ci] in ("", None) and f and ri < MAX_ROWS and ci < MAX_COLS:
                    grid[ri][ci] = "'" + C.clean_text(f, MAX_CELL - 1)           # sin valor en caché: queda el texto, inerte
            rows, n = _build(grid, rep, nm)
            sh = {"name": nm, "columns": n, "rows": rows}
            flags_all.append(flags)
            sheets.append(sh)
        if not sheets:
            raise ImportRejected("corrupt", "el libro no tiene pestañas de datos")
        for sh, fl in zip(sheets, flags_all, strict=False):
            _date_cols(sh)
        names_new = [s["name"] for s in sheets]
        for sh in sheets:                                   # referencias a pestañas renombradas/descartadas: fuera del libro → literal
            for r, row in enumerate(sh["rows"]):
                for c, v in enumerate(row):
                    if isinstance(v, str) and v.startswith("=") and not E.formula_supported(v, names_new):
                        rep.drop("unsupported_formula", f"{sh['name']}!{E.col_name(c)}{r + 1}", f"{v[:120]} → texto literal")
                        row[c] = "'" + v
    finally:
        try:
            wb.close()
        except Exception:                                     # pragma: no cover
            pass
    rep.stats = {"sheets": len(sheets), "rows": sum(len(s["rows"]) for s in sheets), "formulas": sum(1 for s in sheets for r in s["rows"] for v in r if isinstance(v, str) and v.startswith("="))}
    return {"version": 2, "sheets": sheets, "active": 0}


def used_final(used, names_all):
    return names_all


def _date_cols(sh: dict) -> None:
    """Columna cuyos valores (salvo la cabecera) son todos fechas ISO → tipo «date» con una fila de cabecera."""
    from app.artifacts.sheet_functions import iso_to_serial
    rows, n = sh["rows"], sh["columns"]
    cols = []
    typed = False
    for c in range(n):
        vals = [r[c] for r in rows[1:] if r[c] not in ("", None)]
        if vals and all(isinstance(v, str) and len(v) == 10 and iso_to_serial(v) is not None for v in vals):
            first = rows[0][c]
            if first in ("", None) or not (isinstance(first, str) and iso_to_serial(first) is not None) or True:
                cols.append({"type": "date"})
                typed = True
                continue
        cols.append({"type": "auto"})
    if typed:
        while cols and cols[-1] == {"type": "auto"}:
            cols.pop()
        sh["cols"] = cols
        sh["header_rows"] = 1
