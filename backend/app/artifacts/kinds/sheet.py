"""sheet.py — «Hoja»: libro de cálculo con pestañas (UX-011 F1, ART2-011 v2).

Contenido v1 (se conserva tal cual, se abre y se guarda sin cambios): {"columns": n, "rows": [[celda, …], …]} = un libro de una hoja.
Contenido v2: {"version": 2, "sheets": [{"name", "columns", "rows", "cols"?, "header_rows"?, "cf"?}, …], "active": n}.
  · celda: número, texto, lógico (solo v2) o fórmula (texto que empieza por «=»). «'=…» es texto literal.
  · `cols[i]` = {"type": auto|text|number|percent|date|boolean|select|checkbox, "options": [...]} (los tipos se comprueban desde `header_rows`).
    `format` (eur, usd, gbp, chf, int, dec, pct, date) solo cambia cómo se enseña el número, no el número.
  · `cf` = formato condicional DECLARATIVO (rango + operador + estilo); nunca se evalúa código. `scale`, `bar` e `icons` son escala de color, barra e iconos.
  · `freeze` {rows, cols}, `filter` «A3:D9» y `charts` [{kind, title, range, at}] salen nativos en Excel. `theme` (del libro) es el estilo por valor.
Las fórmulas las calcula `sheet_engine` (analizador propio, lista cerrada de funciones en `sheet_functions`, sin `eval`). Una referencia
circular o un error da «#REF!»/«#ERR!»… en esa celda, no tumba el libro.
Operaciones propias para el agente: `cell_set {ref, value}` (ref «B3» o «Hoja2!B3»), `range_fill {range, value}`, `sheet_add`, `sheet_rename`,
`sheet_remove`, `sheet_active`, `cf_set {sheet?, rules}`, `col_type {sheet?, column, type, options?}`. Una operación de v2 sobre un contenido
v1 lo migra antes, sin pérdida (la hoja única pasa a llamarse «Hoja1»).
Exporta CSV (hoja activa, valores, sin inyección de fórmulas), XLSX (pestañas, fórmulas vivas solo si el motor las soporta, formato condicional,
listas desplegables; VERIFICADO celda a celda al reabrir) y JSON (especificación + valores calculados + formato condicional).
"""
from __future__ import annotations

import copy
import io
import re
from pathlib import Path

from app.artifacts import export_fidelity
from app.artifacts import sheet_engine as E
from app.artifacts import sheet_functions as F
from app.artifacts.kinds import ExportError, Kind, register, safe_name
from app.artifacts.sheet_engine import MAX_CELL, MAX_COLS, MAX_ROWS, MAX_SHEETS, col_name, evaluate, formula_supported  # noqa: F401  (API pública)
from app.environments import design_system as D
from app.environments import sheets_engine, xlsx_patch

_REF = re.compile(r"^([A-Z])([1-9][0-9]{0,3})$")
COL_TYPES = ("auto", "text", "number", "percent", "date", "boolean", "select", "checkbox")
_BAD_NAME = re.compile(r"[\[\]:*?/\\]")


def parse_ref(ref: str) -> tuple[int, int]:
    """«B3» → (fila 2, columna 1). ValueError si no es una referencia válida."""
    m = _REF.match(str(ref).strip().upper())
    if not m:
        raise ValueError(f"referencia de celda no válida: «{ref}» (usa A1…Z{MAX_ROWS})")
    return int(m.group(2)) - 1, ord(m.group(1)) - 65


def _cells_in(a: str, b: str) -> list[tuple[int, int]]:
    (r1, c1), (r2, c2) = parse_ref(a), parse_ref(b)
    return [(r, c) for r in range(min(r1, r2), max(r1, r2) + 1) for c in range(min(c1, c2), max(c1, c2) + 1)]


def _split_ref(ref: str) -> tuple[str | None, str]:
    """«Hoja2!B3» / «'Mi hoja'!B3» → («Hoja2», «B3»); sin «!» → (None, ref)."""
    s = str(ref or "").strip()
    if "!" not in s:
        return None, s
    name, _, rest = s.rpartition("!")
    if len(name) >= 2 and name[0] == name[-1] == "'":
        name = name[1:-1].replace("''", "'")
    return name, rest


def check_sheet_name(name, existing: list[str] = ()) -> str:
    if not isinstance(name, str) or not 1 <= len(name) <= 31 or _BAD_NAME.search(name) or name != name.strip() or name[0] == "'" or name[-1] == "'":
        raise ValueError(f"nombre de pestaña no válido «{name}» (1–31 caracteres, sin []:*?/\\ ni apóstrofos en los extremos)")
    if name.casefold() in {e.casefold() for e in existing}:
        raise ValueError(f"ya existe una pestaña llamada «{name}»")
    return name


def check_cell(col: dict | None, v, where: str, v2: bool = True) -> None:
    """Un valor contra el tipo de su columna. Se rechaza; no se «arregla» en silencio."""
    if v is None or v == "" or (isinstance(v, str) and v.startswith("=")):
        return
    if isinstance(v, bool):
        if not v2:
            raise ValueError(f"{where}: cada celda es número, texto o fórmula")
    elif not isinstance(v, (int, float, str)):
        raise ValueError(f"{where}: cada celda es número, texto o fórmula")
    if isinstance(v, str) and len(v) > MAX_CELL:
        raise ValueError(f"{where}: celda de más de {MAX_CELL} caracteres")
    if isinstance(v, float) and v != v:
        raise ValueError(f"{where}: número no válido")
    t = (col or {}).get("type", "auto")
    if t in ("number", "percent"):
        if isinstance(v, bool) or not (F.is_num(v) or (isinstance(v, str) and F._NUM.match(v.strip()))):
            raise ValueError(f"{where}: la columna es numérica (usa un número o una fórmula)")
    elif t == "date":
        if not (isinstance(v, str) and F.iso_to_serial(v) is not None) and not (F.is_num(v) and not isinstance(v, bool)):
            raise ValueError(f"{where}: la columna es de fechas (usa AAAA-MM-DD)")
    elif t in ("boolean", "checkbox"):
        if not isinstance(v, bool):
            raise ValueError(f"{where}: la columna es de casillas (verdadero o falso)")
    elif t == "select":
        if not isinstance(v, str) or v not in (col.get("options") or []):
            raise ValueError(f"{where}: el valor debe ser una de las opciones: {', '.join(col.get('options') or [])}")


def _check_col_def(c, w: str) -> dict:
    if c is None:
        return {}
    if not isinstance(c, dict) or set(c) - {"type", "options", "format"}:
        raise ValueError(f"{w}: objeto {{type, options?, format?}}")
    if "format" in c and c["format"] not in sheets_engine.FORMATS:
        raise ValueError(f"{w}.format: uno de {', '.join(sheets_engine.FORMATS)}")
    t = c.get("type", "auto")
    if t not in COL_TYPES:
        raise ValueError(f"{w}.type: uno de {', '.join(COL_TYPES)}")
    if t == "select":
        o = c.get("options")
        if not isinstance(o, list) or not 1 <= len(o) <= 50 or any(not isinstance(x, str) or not x or len(x) > 60 or "," in x for x in o) or sum(len(x) + 1 for x in o) > 250:
            raise ValueError(f"{w}.options: de 1 a 50 textos sin comas (máx. 250 caracteres en total)")
    elif "options" in c:
        raise ValueError(f"{w}.options: solo con type «select»")
    return c


def validate_v2(content: dict) -> dict:
    extra = set(content) - {"version", "sheets", "active", "theme"}
    if extra or "rows" in content or "columns" in content:
        raise ValueError("una hoja v2 solo tiene {version, sheets, active, theme}; no mezcles «rows»/«columns» de v1")
    if "theme" in content:
        D.check_content(content["theme"])
    if content.get("version", 2) != 2:
        raise ValueError("«version» debe ser 2")
    sheets = content["sheets"]
    if not isinstance(sheets, list) or not 1 <= len(sheets) <= MAX_SHEETS:
        raise ValueError(f"«sheets» debe tener entre 1 y {MAX_SHEETS} pestañas")
    active = content.get("active", 0)
    if isinstance(active, bool) or not isinstance(active, int) or not 0 <= active < len(sheets):
        raise ValueError("«active» debe ser el índice de una pestaña")
    names: list[str] = []
    for si, s in enumerate(sheets):
        w = f"pestaña {si + 1}"
        if not isinstance(s, dict) or set(s) - {"name", "columns", "rows", "cols", "header_rows", "cf", "freeze", "filter", "charts"}:
            raise ValueError(f"{w}: campos permitidos: name, columns, rows, cols, header_rows, cf, freeze, filter, charts")
        names.append(check_sheet_name(s.get("name"), names))
        n = s.get("columns")
        if not isinstance(n, int) or isinstance(n, bool) or not 1 <= n <= MAX_COLS:
            raise ValueError(f"{w}: «columns» debe ser un entero entre 1 y {MAX_COLS}")
        rows = s.get("rows")
        if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_ROWS:
            raise ValueError(f"{w}: «rows» debe tener entre 1 y {MAX_ROWS} filas")
        cols = s.get("cols", [])
        if not isinstance(cols, list) or len(cols) > n:
            raise ValueError(f"{w}: «cols» es una lista de como mucho {n} definiciones")
        defs = [_check_col_def(c, f"{w}.cols[{i}]") for i, c in enumerate(cols)]
        hr = s.get("header_rows", 0)
        if isinstance(hr, bool) or not isinstance(hr, int) or not 0 <= hr <= 10:
            raise ValueError(f"{w}: «header_rows» entre 0 y 10")
        if "cf" in s:
            E.validate_cf(s["cf"])
        sheets_engine.validate(s, w)
        for i, row in enumerate(rows):
            if not isinstance(row, list) or len(row) > n:
                raise ValueError(f"{w}, fila {i + 1}: debe ser una lista de como mucho {n} celdas")
            for j, cell in enumerate(row):
                check_cell(defs[j] if j < len(defs) and i >= hr else None, cell, f"{w}, {col_name(j)}{i + 1}")
    return content


def _cf_ops_sheet(content, name):
    sheets = E.sheets_of(content)
    if name is None:
        return E.is_v2(content) and content.get("active", 0) or 0
    for i, s in enumerate(sheets):
        if s["name"].casefold() == str(name).casefold():
            return i
    raise ValueError(f"no existe la pestaña «{name}» (hay: {', '.join(s['name'] for s in sheets)})")


def _apply1(doc, op: dict) -> None:
    """Aplica en el sitio una operación que YO acabo de generar (rutas conocidas) sobre la copia de trabajo de expand_ops."""
    parts = [p.replace("~1", "/").replace("~0", "~") for p in op["path"][1:].split("/")]
    cur = doc
    for p in parts[:-1]:
        cur = cur[int(p)] if isinstance(cur, list) else cur[p]
    key = parts[-1]
    if isinstance(cur, list):
        if op["op"] == "add":
            cur.append(op["value"]) if key == "-" else cur.insert(int(key), op["value"])
        elif op["op"] == "set":
            cur[int(key)] = op["value"]
        else:
            del cur[int(key)]
    elif op["op"] == "remove":
        del cur[key]
    else:
        cur[key] = op["value"]


class Sheet(Kind):
    name, label, formats = "sheet", "Hoja", ("csv", "xlsx", "json")
    empty_template = "vacia"
    templates = {
        "vacia": {"columns": 5, "rows": [["", "", "", "", ""] for _ in range(10)]},
        "presupuesto": {"columns": 3, "rows": [["Concepto", "Importe", ""], ["Alquiler", 800, ""], ["Comida", 300, ""], ["Transporte", 60, ""],
                                                ["Total", "=SUM(B2:B4)", ""]]},
        "presupuesto3": {"version": 2, "active": 2, "sheets": [
            {"name": "Ingresos", "columns": 3, "header_rows": 1, "cols": [{"type": "text"}, {"type": "text"}, {"type": "number"}],
             "rows": [["Mes", "Concepto", "Importe"], ["2026-01", "Nómina", 1800], ["2026-01", "Extra", 200], ["2026-02", "Nómina", 1800],
                      ["2026-02", "Extra", 0], ["Total", "", "=SUM(C2:C5)"]]},
            {"name": "Gastos", "columns": 3, "header_rows": 1, "cols": [{"type": "text"}, {"type": "text"}, {"type": "number"}],
             "rows": [["Categoría", "Mes", "Importe"], ["Alquiler", "2026-01", 800], ["Comida", "2026-01", 300], ["Alquiler", "2026-02", 800],
                      ["Comida", "2026-02", 320], ["Total", "", "=SUM(C2:C5)"]]},
            {"name": "Resumen", "columns": 2, "header_rows": 1,
             "cf": [{"range": "B4:B5", "op": "lt", "value": 0, "style": {"bg": "red", "color": "red", "bold": True}}],
             "rows": [["Concepto", "Valor"], ["Ingresos", "=Ingresos!C6"], ["Gastos", "=Gastos!C6"], ["Ahorro", "=B2-B3"],
                      ["Tasa de ahorro", "=IFERROR(B4/B2,0)"], ["Alquiler", '=SUMIF(Gastos!A2:A5,"Alquiler",Gastos!C2:C5)'],
                      ["Comida feb", '=SUMIFS(Gastos!C2:C5,Gastos!A2:A5,"Comida",Gastos!B2:B5,"2026-02")']]}]},
    }

    # ───────────── validación ─────────────
    def validate(self, content) -> dict:
        if not isinstance(content, dict):
            raise ValueError("una hoja es un objeto {columns, rows} (v1) o {version, sheets, active} (v2)")
        if "sheets" in content:
            return validate_v2(content)
        n = content.get("columns")
        if not isinstance(n, int) or isinstance(n, bool) or not 1 <= n <= MAX_COLS:
            raise ValueError(f"«columns» debe ser un entero entre 1 y {MAX_COLS}")
        rows = content.get("rows")
        if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_ROWS:
            raise ValueError(f"«rows» debe tener entre 1 y {MAX_ROWS} filas")
        for i, row in enumerate(rows):
            if not isinstance(row, list) or len(row) > n:
                raise ValueError(f"fila {i + 1}: debe ser una lista de como mucho {n} celdas")
            for cell in row:
                if cell is not None and (isinstance(cell, bool) or not isinstance(cell, (int, float, str))):
                    raise ValueError(f"fila {i + 1}: cada celda es número, texto o fórmula")
                if isinstance(cell, str) and len(cell) > MAX_CELL:
                    raise ValueError(f"fila {i + 1}: celda de más de {MAX_CELL} caracteres")
        return content

    # ───────────── operaciones del agente ─────────────
    def expand_ops(self, content: dict, ops: list[dict]) -> list[dict]:
        out: list[dict] = []
        work = copy.deepcopy(content)

        def emit(*new):
            for o in new:
                _apply1(work, copy.deepcopy(o))
                out.append(o)

        def to_v2():
            nonlocal work
            if not E.is_v2(work):
                emit({"op": "add", "path": "/version", "value": 2},
                     {"op": "add", "path": "/sheets", "value": [{"name": E.DEFAULT_SHEET, "columns": work["columns"], "rows": copy.deepcopy(work["rows"])}]},
                     {"op": "add", "path": "/active", "value": 0},
                     {"op": "remove", "path": "/rows"}, {"op": "remove", "path": "/columns"})

        def locate(sheet_name):
            """(índice de pestaña, prefijo de ruta). Un nombre en un v1 solo vale si es «Hoja1» (la hoja única)."""
            if not E.is_v2(work):
                if sheet_name is None or str(sheet_name).casefold() == E.DEFAULT_SHEET.casefold():
                    return 0, ""
                raise ValueError(f"no existe la pestaña «{sheet_name}»; crea pestañas con «sheet_add»")
            return _cf_ops_sheet(work, sheet_name), None

        def put(si: int, r: int, c: int, v):
            v2 = E.is_v2(work)
            base = f"/sheets/{si}" if v2 else ""
            sh = work["sheets"][si] if v2 else work
            if c >= sh["columns"]:
                raise ValueError(f"columna {col_name(c)} fuera de la hoja ({sh['columns']} columnas)")
            if r >= MAX_ROWS:
                raise ValueError(f"fila {r + 1} fuera de la hoja (máx. {MAX_ROWS})")
            defs = sh.get("cols") or []
            if v2 and r >= sh.get("header_rows", 0) and c < len(defs):
                check_cell(defs[c], v, f"{col_name(c)}{r + 1}")
            while len(sh["rows"]) <= r:
                emit({"op": "add", "path": f"{base}/rows/{len(sh['rows'])}", "value": [""] * sh["columns"]})
            if len(sh["rows"][r]) <= c:                           # fila corta: se rellena hasta el ancho de la hoja
                emit({"op": "set", "path": f"{base}/rows/{r}", "value": list(sh["rows"][r]) + [""] * (sh["columns"] - len(sh["rows"][r]))})
            emit({"op": "set", "path": f"{base}/rows/{r}/{c}", "value": v})

        for o in ops:
            kind = o.get("op") if isinstance(o, dict) else None
            if kind == "cell_set":
                # Algunos modelos locales envuelven ref y value en value.
                # La selección y el guardado pasan por esta misma expansión.
                nested = o.get("value")
                if "ref" not in o and isinstance(nested, dict) and set(nested) == {"ref", "value"} and (
                        (o.get("path") in (None, "") or re.fullmatch(r"/widgets/[0-9]+/cell_set", str(o["path"]))) and set(o) <= {"op", "value", "path"}):
                    o = nested
                if not isinstance(o.get("ref"), str) or not o["ref"].strip() or "value" not in o:
                    raise ValueError('Usa {"op":"cell_set","ref":"B2","value":"texto"} con la referencia solicitada y sin path.')
                sn, ref = _split_ref(o["ref"])
                si, _ = locate(sn)
                put(si, *parse_ref(ref), o.get("value"))
            elif kind == "range_fill":
                sn, rng = _split_ref(o.get("range", ""))
                si, _ = locate(sn)
                a, _, b = rng.partition(":")
                for r, c in _cells_in(a, b or a):
                    put(si, r, c, o.get("value"))
            elif kind == "sheet_add":
                to_v2()
                names = [s["name"] for s in work["sheets"]]
                if len(names) >= MAX_SHEETS:
                    raise ValueError(f"máximo {MAX_SHEETS} pestañas")
                n = o.get("columns", 5)
                if not isinstance(n, int) or isinstance(n, bool) or not 1 <= n <= MAX_COLS:
                    raise ValueError(f"«columns» debe ser un entero entre 1 y {MAX_COLS}")
                rows = o.get("rows")
                if rows is None:
                    rows = [[""] * n for _ in range(10)]
                emit({"op": "add", "path": "/sheets/-", "value": {"name": check_sheet_name(o.get("name"), names), "columns": n, "rows": rows}})
            elif kind == "sheet_rename":
                to_v2()
                names = [s["name"] for s in work["sheets"]]
                si = _cf_ops_sheet(work, o.get("from"))
                old = names[si]
                new = check_sheet_name(o.get("to"), [x for x in names if x != old])
                emit({"op": "set", "path": f"/sheets/{si}/name", "value": new})
                for sj, s in enumerate(work["sheets"]):               # las fórmulas que apuntaban a la pestaña siguen apuntando a ella
                    for r, row in enumerate(s["rows"]):
                        for c, v in enumerate(row):
                            if isinstance(v, str) and v.startswith("=") and (old + "!" in v or "'" + old.replace("'", "''") + "'!" in v):
                                nv = E.rename_sheet_in(v, old, new)
                                if nv != v:
                                    emit({"op": "set", "path": f"/sheets/{sj}/rows/{r}/{c}", "value": nv})
            elif kind == "sheet_remove":
                to_v2()
                si = _cf_ops_sheet(work, o.get("name"))
                if len(work["sheets"]) == 1:
                    raise ValueError("no se puede quitar la única pestaña")
                emit({"op": "remove", "path": f"/sheets/{si}"})
                if work.get("active", 0) >= len(work["sheets"]) or work.get("active", 0) == si:
                    emit({"op": "set", "path": "/active", "value": 0})
            elif kind == "sheet_active":
                to_v2()
                emit({"op": "set", "path": "/active", "value": _cf_ops_sheet(work, o.get("name"))})
            elif kind == "cf_set":
                to_v2()
                si = _cf_ops_sheet(work, o.get("sheet"))
                emit({"op": "add", "path": f"/sheets/{si}/cf", "value": E.validate_cf(o.get("rules", []))})
            elif kind == "col_type":
                to_v2()
                si = _cf_ops_sheet(work, o.get("sheet"))
                c = ord(str(o.get("column", "")).strip().upper()[:1] or "?") - 65
                sh = work["sheets"][si]
                if not 0 <= c < sh["columns"]:
                    raise ValueError(f"columna «{o.get('column')}» fuera de la hoja")
                d = _check_col_def({k: o[k] for k in ("type", "options", "format") if k in o}, "col_type")
                cols = list(sh.get("cols") or [])
                cols += [{"type": "auto"}] * (c + 1 - len(cols))
                cols[c] = d or {"type": "auto"}
                emit({"op": "add", "path": f"/sheets/{si}/cols", "value": cols})
            elif kind == "sheet_view":                                # paneles fijos, filtro y gráficos: null los quita
                to_v2()
                si = _cf_ops_sheet(work, o.get("sheet"))
                if not set(o) & {"freeze", "filter", "charts"} or set(o) - {"op", "sheet", "freeze", "filter", "charts"}:
                    raise ValueError("sheet_view: indica freeze, filter y/o charts")
                sheets_engine.validate({**{k: work["sheets"][si][k] for k in ("columns", "rows")}, **{k: o[k] for k in ("freeze", "filter", "charts") if o.get(k)}}, "sheet_view")
                for k in ("freeze", "filter", "charts"):
                    if o.get(k):
                        emit({"op": "add", "path": f"/sheets/{si}/{k}", "value": o[k]})
                    elif k in o and k in work["sheets"][si]:
                        emit({"op": "remove", "path": f"/sheets/{si}/{k}"})
            else:
                out.append(o)
                if isinstance(o, dict) and o.get("op") in ("set", "add", "remove") and isinstance(o.get("path"), str):
                    try:
                        _apply1(work, copy.deepcopy(o))                              # mejor esfuerzo: las siguientes operaciones ven la estructura nueva
                    except (KeyError, IndexError, ValueError, TypeError):
                        pass
        return out

    # ───────────── exportación ─────────────
    def export(self, art: dict, fmt: str, directory: Path):
        self._check_fmt(fmt)
        from app.docspec.schema import xml_safe
        spec = xml_safe(art["content"])            # AUD-FILES-04: controles C0 (\x07, \x1b…) rompían docx/pptx/xlsx
        book = E.evaluate_book(spec)
        act = book["sheets"][book["active"]]
        if fmt == "json":
            import json
            payload = {"spec": spec, "values": act["values"], "sheets": book["sheets"], "active": book["active"], "cycles": book["cycles"]}
            return json.dumps(payload, ensure_ascii=False, indent=1).encode("utf-8"), "application/json", safe_name(art["title"], "json")
        if fmt == "csv":
            import csv
            buf = io.StringIO()
            w = csv.writer(buf)
            for row in act["values"]:
                w.writerow(["'" + v if isinstance(v, str) and v.startswith(("=", "+", "-", "@")) else v for v in row])   # sin inyección de fórmulas
            data = buf.getvalue().encode("utf-8")
            export_fidelity.finish("sheet", spec, "csv", data)
            return data, "text/csv; charset=utf-8", safe_name(art["title"], "csv")
        original = Path(directory) / "assets" / ORIGINAL if directory else None
        data = _patched(spec, book, original.read_bytes()) if original is not None and original.is_file() else None
        propio = data is None
        data = data or _xlsx(spec, book)
        fallos = xlsx_patch.problems(data, allow=frozenset() if propio else xlsx_patch.errors_in(original.read_bytes()))
        if (roto := [p for p in fallos if not p.startswith("«") or "!" not in p]):
            raise ExportError("el XLSX no pasa la comprobación: " + "; ".join(roto[:3]))
        export_fidelity.finish("sheet", spec, "xlsx", data, warnings=[f"fórmula con error, {p}" for p in fallos[:8]] + ([] if propio else ["se ha conservado tu archivo original y solo se han cambiado sus celdas"]))
        return data, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", safe_name(art["title"], "xlsx")


# ───────────── XLSX ─────────────
ORIGINAL = "original.xlsx"          # asset con el libro importado: si solo cambian celdas, se edita ese archivo en vez de escribir otro


def _results(spec: dict, book: dict) -> dict[int, dict[str, object]]:
    """Resultado de cada fórmula, para que quien no recalcula (vista previa, lectores de datos) no vea celdas vacías."""
    out: dict[int, dict[str, object]] = {}
    for i, (s, v) in enumerate(zip(E.sheets_of(spec), book["sheets"], strict=True)):
        for r, row in enumerate(s["rows"]):
            for c, x in enumerate(row):
                if isinstance(x, str) and x.startswith("=") and r < len(v["values"]) and c < len(v["values"][r]):
                    y = v["values"][r][c]
                    if y not in (None, "") and not (isinstance(y, str) and y.startswith("#") and y not in xlsx_patch.ERRORS):
                        out.setdefault(i, {})[f"{col_name(c)}{r + 1}"] = y
    return out


def _at(rows: list[list], r: int, c: int):
    v = rows[r][c] if r < len(rows) and c < len(rows[r]) else ""
    return "" if v is None else v


def _patched(spec: dict, book: dict, original: bytes) -> bytes | None:
    """El libro que se importó, con SOLO las celdas cambiadas. None si ha cambiado algo más (pestañas, formato, gráficos): entonces se escribe entero."""
    from app.artifacts.importers import ImportRejected, import_file
    try:
        base = import_file(ORIGINAL, original)["content"]
        antes, ahora = E.sheets_of(base), E.sheets_of(spec)
        aparte = lambda s: {k: v for k, v in s.items() if k not in ("rows", "columns") and v not in ([], None)}     # noqa: E731
        if len(xlsx_patch.worksheets(original)) != len(ahora) or [aparte(s) for s in antes] != [aparte(s) for s in ahora] or spec.get("theme"):
            return None
        names, edits = [s["name"] for s in ahora], {}
        for i, (a, b) in enumerate(zip(antes, ahora, strict=True)):
            for r in range(max(len(a["rows"]), len(b["rows"]))):
                for c in range(max(a["columns"], b["columns"])):
                    x, y = _at(a["rows"], r, c), _at(b["rows"], r, c)
                    if x != y or isinstance(x, bool) != isinstance(y, bool):
                        t = (b.get("cols") or [])[c:c + 1]
                        val, literal = _xlsx_value(y, names, t[0].get("type") if t and r >= b.get("header_rows", 0) else None)
                        edits.setdefault(i, {})[f"{col_name(c)}{r + 1}"] = "'" + val if literal else val
        return xlsx_patch.patch(original, edits, _results(spec, book)) if edits else original
    except (ImportRejected, xlsx_patch.PatchError) as exc:
        import logging
        logging.getLogger(__name__).info("el libro original no se puede editar en su sitio: %s", type(exc).__name__)
        return None


def _xl_lit(v) -> str:
    return str(v) if F.is_num(v) else '"' + str(v).replace('"', '""') + '"'


def _xlsx_value(v, names, coltype):
    """(valor para la celda, ¿es texto forzado?). Fórmulas: solo las que el motor soporta, normalizadas; el resto, texto."""
    import datetime as dt
    if isinstance(v, str) and v.startswith("="):
        if formula_supported(v, names):
            return E.canonical(v, excel=True), False
        return v, True
    if isinstance(v, str) and v[:1] == "'" and v[1:2] in ("=", "+", "-", "@"):
        return v[1:], True
    if coltype == "date" and isinstance(v, str):
        s = F.iso_to_serial(v)
        if s is not None:
            return dt.date.fromordinal(F.serial_to_date(s).toordinal()), False
    return v, False


def _xlsx(spec: dict, book: dict | None = None) -> bytes:
    from openpyxl import Workbook, load_workbook
    from openpyxl.formatting.rule import CellIsRule, FormulaRule
    from openpyxl.styles import Font, PatternFill
    from openpyxl.worksheet.datavalidation import DataValidation
    sheets = E.sheets_of(spec)
    names = [s["name"] for s in sheets]
    wb = Workbook()
    wb.remove(wb.active)
    expected: list[dict] = []
    st_libro = D.from_content(spec.get("theme"))
    for s in sheets:
        ws = wb.create_sheet(title=s["name"])
        defs = s.get("cols") or []
        hr = s.get("header_rows", 0)
        exp = {}
        for r, row in enumerate(s["rows"], start=1):
            for c, v in enumerate(row, start=1):
                if v in (None, ""):
                    continue
                t = (defs[c - 1] or {}).get("type") if c - 1 < len(defs) and r > hr else None
                val, force = _xlsx_value(v, names, t)
                cell = ws.cell(row=r, column=c, value=val)
                if force:
                    cell.data_type = "s"                      # SA3-05: texto, no fórmula viva (WEBSERVICE, DDE…)
                if t == "date":
                    cell.number_format = "yyyy-mm-dd"
                elif t == "percent":
                    cell.number_format = "0.00%"
                exp[(r, c)] = (val, force)
        for ci, d in enumerate(defs, start=1):
            if (d or {}).get("type") in ("select", "checkbox", "boolean"):
                opts = d.get("options") if d["type"] == "select" else ["TRUE", "FALSE"]
                dv = DataValidation(type="list", formula1='"' + ",".join(opts) + '"', allow_blank=True)
                ws.add_data_validation(dv)
                dv.add(f"{col_name(ci - 1)}{hr + 1}:{col_name(ci - 1)}{MAX_ROWS}")
        for rule in s.get("cf") or []:
            r1, c1, r2, c2 = E.parse_range(rule["range"])
            if rule["op"] in E.VISUAL_OPS:
                ws.conditional_formatting.add(f"{col_name(c1)}{r1 + 1}:{col_name(c2)}{r2 + 1}", sheets_engine.visual_rule(rule, st_libro))
                continue
            rng = f"{col_name(c1)}{r1 + 1}:{col_name(c2)}{r2 + 1}"
            tl = f"{col_name(c1)}{r1 + 1}"
            st = E.resolve_style(rule["style"])
            fill = PatternFill(start_color="FF" + st["bg"][1:], end_color="FF" + st["bg"][1:], fill_type="solid") if "bg" in st else None
            font = Font(color=("FF" + st["color"][1:]) if "color" in st else None, bold=st.get("bold")) if ("color" in st or "bold" in st) else None
            op, v1, v2 = rule["op"], rule.get("value"), rule.get("value2")
            if op in ("gt", "ge", "lt", "le", "eq", "ne", "between"):
                o = {"gt": "greaterThan", "ge": "greaterThanOrEqual", "lt": "lessThan", "le": "lessThanOrEqual", "eq": "equal", "ne": "notEqual", "between": "between"}[op]
                xr = CellIsRule(operator=o, formula=[_xl_lit(v1)] + ([_xl_lit(v2)] if op == "between" else []), fill=fill, font=font, stopIfTrue=True)
            else:
                q = lambda x: str(x).replace('"', '""')  # noqa: E731
                f = {"contains": f'ISNUMBER(SEARCH("{q(v1)}",{tl}))', "begins": f'LEFT({tl},{len(str(v1))})="{q(v1)}"',
                     "ends": f'RIGHT({tl},{len(str(v1))})="{q(v1)}"', "empty": f"LEN(TRIM({tl}))=0", "not_empty": f"LEN(TRIM({tl}))>0",
                     "error": f"ISERROR({tl})"}[op]
                xr = FormulaRule(formula=[f], fill=fill, font=font, stopIfTrue=True)
            ws.conditional_formatting.add(rng, xr)
        sheets_engine.dress(ws, s, st_libro)
        expected.append(exp)
    wb.active = min(int(spec.get("active", 0)) if E.is_v2(spec) else 0, len(sheets) - 1)
    buf = io.BytesIO()
    wb.save(buf)
    data = buf.getvalue()
    try:                                                          # exportación VERIFICADA: se reabre y se compara celda a celda
        back = load_workbook(io.BytesIO(data))
        if back.sheetnames != names:
            raise ExportError("el XLSX generado no tiene las mismas pestañas")
        for ws, exp in zip(back.worksheets, expected, strict=False):
            got = {(c.row, c.column): c.value for row in ws.iter_rows() for c in row if c.value not in (None, "")}
            if set(got) != set(exp):
                raise ExportError(f"el XLSX generado no contiene las mismas celdas en «{ws.title}»")
            for k, (val, _) in exp.items():
                g = got[k]
                if hasattr(g, "date") and hasattr(val, "toordinal"):
                    g = g.date() if hasattr(g, "hour") else g
                if g != val and str(g) != str(val):
                    raise ExportError(f"el XLSX generado difiere en «{ws.title}»!{col_name(k[1] - 1)}{k[0]}")
    except ExportError:
        raise
    except Exception as exc:                                      # pragma: no cover - openpyxl roto
        raise ExportError(f"el XLSX generado no se puede abrir: {exc}") from exc
    return xlsx_patch.patch(data, {}, _results(spec, book or E.evaluate_book(spec)))


register(Sheet())
