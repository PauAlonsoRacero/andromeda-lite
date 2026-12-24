"""schema.py — validación estricta del guion (versión 1). Los mensajes dicen DÓNDE y QUÉ corregir, para que el modelo pueda arreglarlo."""
from __future__ import annotations

import json
import re

VERSION = 1
FORMATS = ("docx", "xlsx", "pptx", "pdf", "md", "html")
MAX_BLOCKS, MAX_TEXT, MAX_ITEMS, MAX_DEPTH = 2000, 20_000, 500, 3
MAX_COLS, MAX_ROWS, MAX_SHEETS, MAX_SLIDES = 60, 5000, 10, 60
COL_TYPES = ("text", "number", "integer", "percent", "date", "boolean")
BLOCKS = ("heading", "paragraph", "list", "table", "image", "pagebreak", "note")
FORMULA_OK = re.compile(r"^=[A-Za-z0-9_+\-*/^().,:;<>=&\"' $%]+$")
FORMULA_FUNCS = {"SUM", "AVERAGE", "MIN", "MAX", "COUNT", "COUNTA", "IF", "ROUND", "ABS", "AND", "OR", "NOT", "SUMIF", "COUNTIF",
                 "AVERAGEIF", "IFERROR", "ROUNDUP", "ROUNDDOWN", "MEDIAN", "CONCATENATE", "LEN", "UPPER", "LOWER", "TODAY", "YEAR", "MONTH", "DAY",
                 # MEJORAS-R5: funciones de hoja comunes y sin efectos fuera de la celda (ni red, ni otros libros, ni referencias indirectas)
                 "SUMIFS", "COUNTIFS", "AVERAGEIFS", "SUMPRODUCT", "PRODUCT", "COUNTBLANK", "INT", "MOD", "POWER", "SQRT", "TRUNC",
                 "VLOOKUP", "HLOOKUP", "INDEX", "MATCH", "LEFT", "RIGHT", "MID", "TRIM", "TEXT", "VALUE", "DATE", "NOW", "WEEKDAY",
                 "EOMONTH", "NETWORKDAYS", "STDEV", "VAR", "LARGE", "SMALL", "RANK", "PROPER", "SUBSTITUTE", "ISBLANK", "ISNUMBER"}
# Nombres de la configuración regional española → los que guarda el archivo (Excel/LibreOffice los traducen al abrir).
FORMULA_ES = {"SUMA": "SUM", "PROMEDIO": "AVERAGE", "CONTAR": "COUNT", "CONTARA": "COUNTA", "SI": "IF", "REDONDEAR": "ROUND",
              "REDONDEAR.MAS": "ROUNDUP", "REDONDEAR.MENOS": "ROUNDDOWN", "SUMAR.SI": "SUMIF", "SUMAR.SI.CONJUNTO": "SUMIFS",
              "CONTAR.SI": "COUNTIF", "CONTAR.SI.CONJUNTO": "COUNTIFS", "PROMEDIO.SI": "AVERAGEIF", "PROMEDIO.SI.CONJUNTO": "AVERAGEIFS",
              "SI.ERROR": "IFERROR", "Y": "AND", "O": "OR", "NO": "NOT", "HOY": "TODAY", "AHORA": "NOW", "MES": "MONTH", "DIA": "DAY",
              "MEDIANA": "MEDIAN", "CONCATENAR": "CONCATENATE", "LARGO": "LEN", "MAYUSC": "UPPER", "MINUSC": "LOWER",
              "BUSCARV": "VLOOKUP", "BUSCARH": "HLOOKUP", "INDICE": "INDEX", "COINCIDIR": "MATCH", "ENTERO": "INT", "RESIDUO": "MOD",
              "POTENCIA": "POWER", "RAIZ": "SQRT", "SUMAPRODUCTO": "SUMPRODUCT", "PRODUCTO": "PRODUCT", "IZQUIERDA": "LEFT",
              "DERECHA": "RIGHT", "EXTRAE": "MID", "ESPACIOS": "TRIM", "TEXTO": "TEXT", "VALOR": "VALUE", "FECHA": "DATE"}
_REF_HOJA = re.compile(r"('([^']{1,31})'|([A-Za-z_][A-Za-z0-9_.]{0,30}))!")
FORBIDDEN_IN_FORMULA = re.compile(r"\[|\]|!|\bHYPERLINK\b|\bWEBSERVICE\b|\bFILTERXML\b|\bEXEC\b|\bCALL\b|\bREGISTER\b|\bDDE\b|\bINDIRECT\b|\bRTD\b|@|#REF!", re.I)
CELL = re.compile(r"^[A-Z]{1,3}[1-9][0-9]{0,6}$")


class SpecError(ValueError):
    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__("; ".join(problems[:8]) + (f" (+{len(problems) - 8} más)" if len(problems) > 8 else ""))


# AUD-FILES-04: caracteres que XML 1.0 prohíbe (controles C0 salvo \t \n \r, sustitutos sueltos, U+FFFE/U+FFFF). Un texto copiado de
# una terminal o de un PDF con, p. ej., \x07 o \x1b hacía fallar python-docx/python-pptx/openpyxl («All strings must be XML
# compatible», IllegalCharacterError) y el documento no se generaba. No se pueden representar en el archivo: se quitan.
_XML_ILEGAL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def xml_safe(v):
    """Quita de los textos (recorriendo listas y objetos) los caracteres que no caben en un documento XML (docx/xlsx/pptx)."""
    if isinstance(v, str):
        return _XML_ILEGAL.sub("", v)
    if isinstance(v, list):
        return [xml_safe(x) for x in v]
    if isinstance(v, dict):
        return {k: xml_safe(x) for k, x in v.items()}
    return v


def load(spec) -> dict:
    if isinstance(spec, str):
        try:
            spec = json.loads(spec)
        except ValueError as exc:
            raise SpecError([f"el guion no es JSON válido ({exc})"]) from None
    if not isinstance(spec, dict):
        raise SpecError(["el guion debe ser un objeto JSON con «version», «format» y el contenido"])
    return xml_safe(spec)


def _txt(v, where, problems, required=True, limit=MAX_TEXT) -> str:
    if not isinstance(v, str):
        if required or v is not None:
            problems.append(f"{where}: debe ser texto")
        return ""
    if required and not v.strip():
        problems.append(f"{where}: no puede estar vacío")
    if len(v) > limit:
        problems.append(f"{where}: supera {limit} caracteres")
    return v


def _list_items(items, where, depth, problems) -> list:
    out = []
    if not isinstance(items, list) or not items:
        problems.append(f"{where}: debe ser una lista no vacía")
        return out
    if len(items) > MAX_ITEMS:
        problems.append(f"{where}: demasiados elementos (máx. {MAX_ITEMS})")
    for i, it in enumerate(items[:MAX_ITEMS]):
        w = f"{where}[{i}]"
        if isinstance(it, str):
            out.append({"text": _txt(it, w, problems), "items": []})
        elif isinstance(it, dict):
            t = _txt(it.get("text"), w + ".text", problems)
            sub = []
            if it.get("items"):
                if depth + 1 >= MAX_DEPTH:
                    problems.append(f"{w}.items: máximo {MAX_DEPTH} niveles de anidación")
                else:
                    sub = _list_items(it["items"], w + ".items", depth + 1, problems)
            out.append({"text": t, "items": sub})
        else:
            problems.append(f"{w}: debe ser texto o {{\"text\":…, \"items\":[…]}}")
    return out


def _table(b, where, problems) -> dict:
    header = b.get("header")
    rows = b.get("rows")
    if not isinstance(rows, list) or not rows:
        problems.append(f"{where}.rows: debe ser una lista de filas")
        return {"header": [], "rows": [], "align": []}
    if len(rows) > MAX_ROWS:
        problems.append(f"{where}.rows: máximo {MAX_ROWS} filas")
    header = header if isinstance(header, list) else None
    ncol = len(header) if header else (len(rows[0]) if isinstance(rows[0], list) else 0)
    if not 1 <= ncol <= MAX_COLS:
        problems.append(f"{where}: entre 1 y {MAX_COLS} columnas")
    out = []
    for r, row in enumerate(rows[:MAX_ROWS]):
        if not isinstance(row, list) or len(row) != ncol:
            problems.append(f"{where}.rows[{r}]: debe tener {ncol} celdas (tiene {len(row) if isinstance(row, list) else 'no es una lista'})")
            continue
        out.append(["" if c is None else str(c) for c in row])
    align = b.get("align") or ["left"] * ncol
    if not (isinstance(align, list) and len(align) == ncol and all(a in ("left", "right", "center") for a in align)):
        problems.append(f"{where}.align: lista de {ncol} valores left|right|center")
        align = ["left"] * ncol
    return {"header": [str(h) for h in header] if header else [], "rows": out, "align": align}


def _blocks(blocks, problems) -> list[dict]:
    out = []
    if not isinstance(blocks, list) or not blocks:
        problems.append("blocks: debe ser una lista no vacía de bloques")
        return out
    if len(blocks) > MAX_BLOCKS:
        problems.append(f"blocks: demasiados bloques (máx. {MAX_BLOCKS})")
    for i, b in enumerate(blocks[:MAX_BLOCKS]):
        w = f"blocks[{i}]"
        if not isinstance(b, dict) or b.get("type") not in BLOCKS:
            problems.append(f"{w}.type: debe ser uno de {', '.join(BLOCKS)}")
            continue
        t = b["type"]
        if t == "heading":
            lvl = b.get("level", 1)
            if lvl not in (1, 2, 3):
                problems.append(f"{w}.level: 1, 2 o 3")
            out.append({"type": t, "level": lvl if lvl in (1, 2, 3) else 1, "text": _txt(b.get("text"), w + ".text", problems, limit=300)})
        elif t in ("paragraph", "note"):
            out.append({"type": t, "text": _txt(b.get("text"), w + ".text", problems)})
        elif t == "list":
            out.append({"type": t, "ordered": bool(b.get("ordered")), "items": _list_items(b.get("items"), w + ".items", 0, problems)})
        elif t == "table":
            out.append({"type": t, **_table(b, w, problems)})
        elif t == "image":
            p = _txt(b.get("path"), w + ".path", problems, limit=300)
            if p and not re.search(r"\.(png|jpe?g)$", p, re.I):
                problems.append(f"{w}.path: solo imágenes .png o .jpg del proyecto")
            out.append({"type": t, "path": p, "caption": _txt(b.get("caption"), w + ".caption", problems, required=False, limit=300)})
        else:
            out.append({"type": t})
    return out


def _fuera_de_comillas(f: str, fn) -> str:
    """Aplica `fn` solo a los trozos fuera de "cadenas"."""
    trozos = f.split('"')
    return '"'.join(fn(t) if i % 2 == 0 else t for i, t in enumerate(trozos))


def normaliza_formula(f, hojas=()) -> tuple[str, str]:
    """MEJORAS-R5 (banco del 26-nov: «fórmula no permitida» con hojas válidas): → (fórmula normalizada, texto para validar).
    Acepta «SUM(B2:B4)» sin «=», nombres en español (SUMA, PROMEDIO, SI…), el separador «;» y referencias a hojas DEL MISMO
    libro («Gastos!B2», «'Mis datos'!A1»). El texto para validar quita solo esas referencias conocidas: cualquier otra (otro
    libro, «[a.xlsx]», una hoja que no existe) sigue llevando «!» y se rechaza como antes."""
    f = str(f or "").strip()
    if f and not f.startswith("=") and re.match(r"^[A-Za-z_][A-Za-z0-9_.]*\(|^\$?[A-Za-z]{1,3}\$?[0-9]", f):
        f = "=" + f
    if f.count('"') % 2:
        return f, f + "\x00"                          # comillas sin cerrar: inválida
    f = _fuera_de_comillas(f, lambda t: re.sub(r"([A-Za-z_][A-Za-z0-9_.]*)\(",
                                               lambda m: FORMULA_ES.get(m.group(1).upper(), m.group(1)) + "(", t).replace(";", ","))
    conocidas = {str(h).strip().lower() for h in hojas if str(h).strip()}
    validar = _fuera_de_comillas(f, lambda t: _REF_HOJA.sub(
        lambda m: "" if (m.group(2) or m.group(3) or "").strip().lower() in conocidas else m.group(0), t))
    return f, validar


def _formula(f, where, problems, hojas=()) -> str:
    f, v = normaliza_formula(f, hojas)
    if not f.startswith("=") or not FORMULA_OK.match(v) or FORBIDDEN_IN_FORMULA.search(v):
        problems.append(f"{where}: fórmula no permitida (solo operaciones y funciones básicas sobre celdas de la misma hoja, sin referencias externas)")
        return ""
    bad = {n.upper() for n in re.findall(r"([A-Za-z_][A-Za-z0-9_.]*)\(", _fuera_de_comillas(v, lambda t: t))} - FORMULA_FUNCS
    if bad:
        problems.append(f"{where}: función no permitida: {', '.join(sorted(bad))}. Permitidas: {', '.join(sorted(FORMULA_FUNCS))}")
        return ""
    if f.count("(") != f.count(")"):
        problems.append(f"{where}: paréntesis sin cerrar")
        return ""
    return f


def _col_letra(j: int) -> str:
    out, n = "", j + 1
    while n:
        n, r = divmod(n - 1, 26)
        out = chr(65 + r) + out
    return out


def _sheets(sheets, problems) -> list[dict]:
    out = []
    if not isinstance(sheets, list) or not sheets or len(sheets) > MAX_SHEETS:
        problems.append(f"sheets: lista de 1 a {MAX_SHEETS} hojas")
        return out
    names = set()
    hojas = [str(s.get("name") or "") for s in sheets if isinstance(s, dict)]
    for i, s in enumerate(sheets):
        w = f"sheets[{i}]"
        if not isinstance(s, dict):
            problems.append(f"{w}: debe ser un objeto")
            continue
        name = _txt(s.get("name"), w + ".name", problems, limit=31)
        if re.search(r"[\[\]:*?/\\]", name) or name.lower() in names:
            problems.append(f"{w}.name: sin []:*?/\\ y distinto en cada hoja")
        names.add(name.lower())
        cols = s.get("columns")
        if not isinstance(cols, list) or not 1 <= len(cols) <= MAX_COLS:
            problems.append(f"{w}.columns: lista de 1 a {MAX_COLS} columnas {{name,type}}")
            cols = []
        cc = []
        for j, c in enumerate(cols):
            if not isinstance(c, dict) or c.get("type", "text") not in COL_TYPES:
                problems.append(f"{w}.columns[{j}].type: uno de {', '.join(COL_TYPES)}")
                continue
            cc.append({"name": _txt(c.get("name"), f"{w}.columns[{j}].name", problems, limit=100), "type": c.get("type", "text"),
                       "format": str(c.get("format") or "")[:40]})
        rows = s.get("rows")
        if not isinstance(rows, list) or len(rows) > MAX_ROWS:
            problems.append(f"{w}.rows: lista de filas (máx. {MAX_ROWS})")
            rows = []
        rr, fs = [], []
        for r, row in enumerate(rows):
            if not isinstance(row, list) or len(row) != len(cc):
                problems.append(f"{w}.rows[{r}]: debe tener {len(cc)} valores (uno por columna)")
                continue
            row = list(row)
            for j, v in enumerate(row):
                # MEJORAS-R5: una fila de total con «=SUM(…)» en una columna numérica es una fórmula (antes: ValueError al generar).
                # En columnas de texto sigue guardándose como texto (nada se evalúa por accidente).
                fv = v.get("formula") if isinstance(v, dict) else v
                if j < len(cc) and cc[j]["type"] != "text" and isinstance(fv, str) and fv.strip().startswith("="):
                    fo = _formula(fv, f"{w}.rows[{r}][{j}]", problems, hojas)
                    if fo:
                        fs.append({"cell": f"{_col_letra(j)}{r + 2}", "formula": fo})
                    row[j] = None
            rr.append(row)
        for k, f in enumerate(s.get("formulas") or []):
            cell = str(f.get("cell", "")) if isinstance(f, dict) else ""
            if not CELL.match(cell):
                problems.append(f"{w}.formulas[{k}].cell: referencia como B14")
                continue
            fo = _formula(f.get("formula"), f"{w}.formulas[{k}].formula", problems, hojas)
            if fo:
                fs.append({"cell": cell, "formula": fo})
        out.append({"name": name, "columns": cc, "rows": rr, "formulas": fs})
    return out


def _slides(slides, problems) -> list[dict]:
    out = []
    if not isinstance(slides, list) or not slides or len(slides) > MAX_SLIDES:
        problems.append(f"slides: lista de 1 a {MAX_SLIDES} diapositivas")
        return out
    for i, s in enumerate(slides):
        w = f"slides[{i}]"
        if not isinstance(s, dict):
            problems.append(f"{w}: debe ser un objeto")
            continue
        d = {"title": _txt(s.get("title"), w + ".title", problems, limit=200), "subtitle": _txt(s.get("subtitle"), w + ".subtitle", problems, False, 300),
             "notes": _txt(s.get("notes"), w + ".notes", problems, False, 2000), "cover": bool(s.get("cover", i == 0 and bool(s.get("subtitle")))),
             "bullets": [], "table": None}
        if s.get("bullets"):
            d["bullets"] = _list_items(s["bullets"], w + ".bullets", 0, problems)
        if s.get("table"):
            d["table"] = _table(s["table"], w + ".table", problems)
        out.append(d)
    return out


def validate(spec) -> dict:
    """Devuelve el guion normalizado o lanza SpecError con TODOS los problemas encontrados (hasta donde se pueda)."""
    spec = load(spec)
    problems: list[str] = []
    if spec.get("version") != VERSION:
        problems.append(f"version: debe ser {VERSION}")
    fmt = spec.get("format")
    if fmt not in FORMATS:
        problems.append(f"format: uno de {', '.join(FORMATS)}")
        raise SpecError(problems)
    out = {"version": VERSION, "format": fmt, "title": _txt(spec.get("title"), "title", problems, required=False, limit=200),
           "lang": str(spec.get("lang") or "es")[:5]}
    if fmt == "xlsx":
        out["sheets"] = _sheets(spec.get("sheets"), problems)
    elif fmt == "pptx":
        out["slides"] = _slides(spec.get("slides"), problems)
    else:
        out["blocks"] = _blocks(spec.get("blocks"), problems)
    if problems:
        raise SpecError(problems)
    return out


def parse_number(v) -> float | int | None:
    """Número real desde int/float o texto con coma decimal («1,5», «1.234,50», «12 %»). None si no es un número."""
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return v
    s = str(v).strip().replace(" ", "").replace(" ", "").replace("€", "").replace("$", "").rstrip("%")
    if not s or not re.fullmatch(r"[-+]?[\d.,]+", s):
        return None
    if "," in s and "." in s:
        dec = "," if s.rfind(",") > s.rfind(".") else "."
        s = s.replace("." if dec == "," else ",", "").replace(dec, ".")
    elif "," in s:
        s = s.replace(",", ".") if s.count(",") == 1 else s.replace(",", "")
    elif re.fullmatch(r"[-+]?\d{1,3}(\.\d{3})+", s):
        s = s.replace(".", "")
    try:
        f = float(s)
    except ValueError:
        return None
    return int(f) if f.is_integer() and "." not in s else f
