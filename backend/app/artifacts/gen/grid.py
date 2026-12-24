"""grid.py — hojas de cálculo y paneles de datos. Las fórmulas se calculan con el motor de la hoja y las consultas se ejecutan de verdad
antes de guardar nada: un error vuelve al modelo con su celda o su consulta."""
from __future__ import annotations

import copy
import csv
import io
import re

from app.artifacts.gen.base import S, Built, GenError, Job, Prompt, Retry, arr, integer, items, obj, one_line, parse_json
from app.artifacts.gen.erase import drop_column

_CELDA = {"type": ["string", "number"]}
_NUM = re.compile(r"^-?\d{1,15}(?:\.\d{1,10})?$")
_MILES = re.compile(r"^-?\d{1,3}(?:\.\d{3})+(?:,\d+)?$|^-?\d{1,15},\d{1,2}$")
_FUNCIONES = "SUM, AVERAGE, MIN, MAX, COUNT, COUNTA, ROUND, IF, IFERROR, SUMIF, SUMIFS, COUNTIF, AVERAGEIF, VLOOKUP, INDEX, MATCH, TODAY, DATE"
_REGLAS = ("Las fórmulas empiezan por «=», con nombres de función en inglés (" + _FUNCIONES + ") y argumentos separados por comas. "
           "Los números van como números, sin símbolo de moneda ni separador de miles; las fechas, AAAA-MM-DD.")


def cell(v):
    """Valor de celda: los números escritos como texto pasan a número; un porcentaje «21%», a 0.21."""
    if v is None or isinstance(v, bool):
        return "" if v is None else str(v)
    if isinstance(v, (int, float)):
        return v
    s = str(v).strip()
    if s.startswith("="):
        return s.replace(";", ",") if '"' not in s else s
    pelado = re.sub(r"\s*[€$£]\s*", "", s)
    if _MILES.match(pelado):
        pelado = pelado.replace(".", "").replace(",", ".")
    if _NUM.match(pelado) and not re.match(r"^-?0\d", pelado):
        return float(pelado) if "." in pelado else int(pelado)
    if (m := re.match(r"^(-?\d{1,6}(?:[.,]\d{1,4})?)\s*%$", s)):
        return round(float(m.group(1).replace(",", ".")) / 100, 8)
    return s[:1000]


def _errores(content: dict, solo: int | None = None) -> list[str]:
    """«B4: =SUMA(B2:B3) da #NAME?» de cada fórmula que falla."""
    from app.artifacts import sheet_engine as E
    libro, out = E.evaluate_book(content), []
    for i, (s, v) in enumerate(zip(E.sheets_of(content), libro["sheets"], strict=True)):
        if solo is not None and i != solo:
            continue
        for r, fila in enumerate(s["rows"]):
            for c, x in enumerate(fila):
                if isinstance(x, str) and x.startswith("="):
                    val = v["values"][r][c] if r < len(v["values"]) and c < len(v["values"][r]) else ""
                    if isinstance(val, str) and val.startswith("#"):
                        out.append(f"{E.col_name(c)}{r + 1}: {x[:80]} da {val}")
    return out


def _vista(content: dict, limite: int) -> str:
    from app.artifacts import sheet_engine as E
    partes = []
    for i, s in enumerate(E.sheets_of(content)):
        act = " (la que se ve)" if i == (content.get("active", 0) if E.is_v2(content) else 0) else ""
        filas = [f"Pestaña «{s['name']}»{act}, {s['columns']} columnas (A–{E.col_name(s['columns'] - 1)})"]
        for r, fila in enumerate(s["rows"], 1):
            if any(x not in (None, "") for x in fila):
                filas.append(f"{r}: " + " | ".join(f"{E.col_name(c)}={x}" for c, x in enumerate(fila) if x not in (None, "")))
        partes.append("\n".join(filas))
    t = "\n\n".join(partes)
    if len(t) > limite:
        raise GenError("too_big")
    return t


def sheet_prompt(job: Job) -> Prompt:
    if job.mode == "create":
        return Prompt("Crea la hoja de cálculo que se pide, con datos reales y completos (de ejemplo verosímiles si no se dan).\n"
                      "Devuelve JSON: `title`, `header` (nombres de columna) y `rows` (filas en el orden de `header`).\n"
                      "La cabecera ocupa la fila 1: la primera fila de `rows` es la fila 2 de la hoja, la segunda la 3, etc. Todo lo que se pueda calcular va con fórmula, "
                      "no con el número ya calculado; si tiene sentido, la última fila es el total.\n" + _REGLAS
                      + '\nEjemplo: {"title":"Ventas","header":["Producto","Unidades","Precio","Total"],"rows":[["Té",4,2.5,"=B2*C2"],["Café",10,3,"=B3*C3"],["Total","=SUM(B2:B3)","","=SUM(D2:D3)"]]}',
                      5000, obj({"title": S(), "header": arr(S(), 1, 12), "rows": arr(arr(_CELDA, 1, 12), 1, 60)}))
    return Prompt("Modifica la hoja como se pide.\nDevuelve JSON con:\n"
                  "- `cells`: lista de {ref, value} con cada celda que cambia (ref como B3, o Pestaña!B3 si no es la que se ve; value vacío para borrar). Una columna nueva usa la primera letra libre "
                  "e incluye su cabecera y todas sus filas.\n"
                  "- `insert_rows`: lista de {before, values} para meter una fila ANTES de la fila indicada (solo si va en medio; al final, usa `cells`).\n"
                  "- `delete_rows`: números de fila que se quitan enteras. `delete_columns`: letras de columna que se quitan enteras (no las vacíes celda a celda).\n"
                  "- `remove`: de la pestaña que se ve, solo si se pide: charts (gráficos), filter (filtro), format (colores y negritas), sheet (la pestaña entera).\n"
                  "- `format`: lista de {range, bg, color, bold} para dar color o negrita (colores #rrggbb).\n"
                  "Deja vacías las listas que no hagan falta. Los números de fila son los que se ven ahora. " + _REGLAS, 5000,
                  obj({"cells": arr(obj({"ref": S(), "value": _CELDA}), 0, 300),
                       "insert_rows": arr(obj({"before": {"type": "integer"}, "values": arr(_CELDA, 1, 26)}), 0, 20),
                       "delete_rows": arr({"type": "integer"}, 0, 50), "delete_columns": arr(S(), 0, 20), "remove": arr(S(enum=["charts", "filter", "format", "sheet"]), 0, 4),
                       "format": arr(obj({"range": S(), "bg": S(), "color": S(), "bold": {"type": "boolean"}}, ["range"]), 0, 20)}, ["cells"]), _vista(job.content, job.limit))


def _quitar_fila(content: dict, si: int, fila: int) -> dict:
    """Quita una fila (base 1) y recoloca las fórmulas. La que la miraba directamente queda como error visible, igual que en Excel."""
    from app.artifacts import sheet_engine as E
    nombre = E.sheets_of(content)[si]["name"]
    ref = re.compile(r"((?:'[^']+'|[A-Za-z_]\w*)!)?(\$?)([A-Z])(\$?)(\d{1,4})(?::(\$?)([A-Z])(\$?)(\d{1,4}))?(?![\w(])")

    def mover(f: str, propia: bool) -> str:
        def uno(m):
            hoja = (m.group(1) or "")[:-1].strip("'")
            if (hoja and hoja != nombre) or (not hoja and not propia):
                return m.group(0)
            a, b = int(m.group(5)), int(m.group(9)) if m.group(9) else None
            if b is None:
                return m.group(0) if a < fila else "#REF!" if a == fila else f"{m.group(1) or ''}{m.group(2)}{m.group(3)}{m.group(4)}{a - 1}"
            a2, b2 = a - (a > fila), b - (b >= fila)
            return "#REF!" if b2 < a2 else f"{m.group(1) or ''}{m.group(2)}{m.group(3)}{m.group(4)}{a2}:{m.group(6)}{m.group(7)}{m.group(8)}{b2}"
        return "".join(p if i % 2 else ref.sub(uno, p) for i, p in enumerate(re.split(r'("[^"]*")', f)))
    c = copy.deepcopy(content)
    hojas = c["sheets"] if E.is_v2(c) else [c]
    del hojas[si]["rows"][fila - 1]
    hojas[si]["rows"] = hojas[si]["rows"] or [[""] * hojas[si]["columns"]]
    from app.environments.sheets_engine import shift
    hojas[si].update(shift(hojas[si], fila + 1, -1))
    for sj, s in enumerate(hojas):
        s["rows"] = [[mover(x, sj == si) if isinstance(x, str) and x.startswith("=") else x for x in f] for f in s["rows"]]
    return c


def sheet_build(job: Job, text: str, truncated: bool) -> Built:
    from app.artifacts import contract
    from app.artifacts import sheet_engine as E
    from app.artifacts.kinds import sheet as K
    d, c = parse_json(text), job.content
    if job.mode == "create":
        cab = [one_line(x, 60) for x in d.get("header") or []] if isinstance(d.get("header"), list) else []
        filas = [[cell(x) for x in r] for r in d.get("rows") or [] if isinstance(r, list)]
        if filas and cab and [str(x) for x in filas[0]] == cab:
            filas = filas[1:]
        if not cab or not filas:
            raise Retry("Faltan la cabecera o las filas. Devuelve {title, header, rows} con la tabla completa.")
        n = min(E.MAX_COLS, max(len(cab), *(len(r) for r in filas)))
        filas = [(r + [""] * n)[:n] for r in [cab, *filas]][:E.MAX_ROWS]
        titulo = one_line(d.get("title"), 80)
        ancho = max(n, 6)
        hoja = {"name": "Hoja1", "columns": ancho, "header_rows": 1, "rows": [r + [""] * (ancho - n) for r in filas] + [[""] * ancho for _ in range(max(3, 14 - len(filas)))]}
        vacias = [i for i, s in enumerate(E.sheets_of(c)) if all(x in (None, "") for f in s["rows"] for x in f)]
        if job.extra.get("append") and not vacias:                          # hoja con datos: lo nuevo va en otra pestaña
            nuevo = E.migrate_v1(c)
            usados = [s["name"] for s in nuevo["sheets"]]
            base = re.sub(r"[\[\]:*?/\\']", " ", titulo)[:24].strip() or "Hoja"
            hoja["name"] = next(x for x in [base, *(f"{base} {k}" for k in range(2, 99))] if x.casefold() not in {u.casefold() for u in usados})
            nuevo["sheets"].append(hoja)
            nuevo["active"] = si = len(nuevo["sheets"]) - 1
        else:
            nuevo, si = {**({"theme": c["theme"]} if c.get("theme") else {}), "version": 2, "sheets": [hoja], "active": 0}, 0
        cuenta = {"rows": len(filas) - 1, "columns": n}
        base_errores: set[str] = set()
    else:
        titulo, si, base_errores = "", None, set(_errores(c))
        nuevo = copy.deepcopy(c)
        act = c.get("active", 0) if E.is_v2(c) else 0
        hojas = lambda: nuevo["sheets"] if E.is_v2(nuevo) else [nuevo]     # noqa: E731
        tocadas = 0
        try:
            for e in items(d, "cells"):
                nombre, ref = K._split_ref(str(e.get("ref") or "").replace("$", ""))
                hi = K._cf_ops_sheet(nuevo, nombre) if nombre and E.is_v2(nuevo) else act
                r, col = K.parse_ref(ref)
                s = hojas()[hi]
                if r >= E.MAX_ROWS:
                    raise ValueError(f"la hoja admite {E.MAX_ROWS} filas")
                s["columns"] = max(s["columns"], col + 1)
                while len(s["rows"]) <= r:
                    s["rows"].append([""] * s["columns"])
                s["rows"][r] += [""] * (col + 1 - len(s["rows"][r]))
                s["rows"][r][col] = cell(e.get("value"))
                tocadas += 1
            hoja_op = {"sheet": E.sheets_of(nuevo)[act]["name"]} if E.is_v2(nuevo) else {}
            quitar = sorted({n for n in map(integer, d.get("delete_rows") or []) if n and n <= len(hojas()[act]["rows"])}, reverse=True)
            for e in sorted(items(d, "insert_rows"), key=lambda x: -(integer(x.get("before")) or 0)):     # de abajo arriba: los números siguen valiendo
                antes = integer(e.get("before"))
                if not antes:
                    continue
                vals = [cell(x) for x in e.get("values") or []][:hojas()[act]["columns"]]
                nuevo = contract.dry_run("sheet", nuevo, [{"op": "add_row", "before": antes, "values": vals, **hoja_op}])
                quitar = [q + (q >= antes) for q in quitar]
                tocadas += 1
            for q in quitar:
                nuevo = _quitar_fila(nuevo, act, q)
                tocadas += 1
            columnas = {ord(x.strip().upper()) - 65 for x in d.get("delete_columns") or [] if isinstance(x, str) and re.fullmatch(r"\s*[A-Za-z]\s*", x)}
            for q in sorted((q for q in columnas if q < hojas()[act]["columns"]), reverse=True):
                nuevo = drop_column(nuevo, act, q)
                tocadas += 1
            for que in d.get("remove") or []:
                if que == "sheet" and E.is_v2(nuevo) and len(nuevo["sheets"]) > 1:
                    del nuevo["sheets"][act]
                    nuevo["active"] = act = min(act, len(nuevo["sheets"]) - 1)
                    tocadas += 1
                elif (clave := {"charts": "charts", "filter": "filter", "format": "cf"}.get(que)) and hojas()[act].pop(clave, None):
                    tocadas += 1
            for e in items(d, "format"):
                estilo = {k: v for k, v in (("bg", e.get("bg")), ("color", e.get("color"))) if re.match(r"^#[0-9a-fA-F]{6}$", str(v or ""))}
                if e.get("bold"):
                    estilo["bold"] = True
                if estilo and e.get("range"):
                    nuevo = contract.dry_run("sheet", nuevo, [{"op": "format_range", "range": str(e["range"]).replace("$", ""), "style": estilo}])
                    tocadas += 1
        except ValueError as exc:
            raise Retry(f"Un cambio no se puede aplicar: {exc}. Corrígelo y devuelve todos los cambios.") from exc
        if nuevo == c:
            raise Retry("No has cambiado ninguna celda. Aplica lo que se pide.")
        cuenta = {"cells": tocadas}
    malas = [x for x in _errores(nuevo, si) if x not in base_errores]
    if malas and not job.final:
        raise Retry("Hay fórmulas que fallan: " + "; ".join(malas[:6]) + ". Recuerda que la cabecera es la fila 1. Corrígelas y devuelve el JSON completo.")
    notas = [{"code": "formula_errors", "n": len(malas)}] if malas else []
    return Built(nuevo, title=titulo, counts=cuenta, notes=notas)


# ── Panel de datos ──
_TIPOS = ["stat", "bar", "line", "pie", "table"]


def dataset_prompt(job: Job) -> Prompt:
    """Sin archivo de datos: primero, la tabla. Los números de la petición mandan; lo demás se rellena y se avisa de que es de ejemplo."""
    return Prompt("Prepara la tabla de datos para el panel que se pide. Usa los números de la petición y de los archivos si los hay; lo que falte, invéntalo de forma verosímil.\n"
                  "Devuelve JSON: `name` (nombre corto), `columns` (nombres en minúsculas, sin espacios ni acentos) y `rows` (entre 12 y 40 filas, una por registro: "
                  "p. ej. mes y categoría en columnas distintas). Los números como números; las fechas AAAA-MM-DD o AAAA-MM. "
                  "`invented`: true si has inventado datos.", 4000,
                  obj({"name": S(), "columns": arr(S(), 2, 7), "rows": arr(arr(_CELDA, 2, 7), 6, 40), "invented": {"type": "boolean"}}))


def dataset_csv(text: str) -> tuple[str, str, bool]:
    """(nombre de archivo, CSV, ¿con datos inventados?)."""
    d = parse_json(text)
    cols: list[str] = []
    import unicodedata
    for x in d.get("columns") or []:
        s = re.sub(r"\W+", "_", unicodedata.normalize("NFKD", str(x)).encode("ascii", "ignore").decode().lower()).strip("_")[:30] or "columna"
        s = "c_" + s if s[0].isdigit() else s
        cols.append(next(y for y in [s, *(f"{s}_{k}" for k in range(2, 30))] if y not in cols))
    filas = [[cell(x) for x in r][:len(cols)] for r in d.get("rows") or [] if isinstance(r, list) and len(r) >= 2]
    if len(cols) < 2 or len(filas) < 2:
        raise Retry("La tabla está vacía. Devuelve {name, columns, rows} con al menos 6 filas.")
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(cols)
    w.writerows([["'" + x if isinstance(x, str) and x[:1] in "=+@" else x for x in r + [""] * (len(cols) - len(r))] for r in filas])
    nombre = re.sub(r"[^a-z0-9]+", "-", unicodedata.normalize("NFKD", str(d.get("name") or "datos")).encode("ascii", "ignore").decode().lower()).strip("-")[:40] or "datos"
    return nombre, buf.getvalue(), d.get("invented") is not False


def _muestra(job: Job) -> str:
    m = job.extra["sample"]
    filas = "\n".join(" | ".join("" if v is None else str(v)[:60] for v in r) for r in m["data"][:8])
    return " | ".join(map(str, m["columns"])) + "\n" + filas


def data_prompt(job: Job) -> Prompt:
    reglas = ("Cada gráfico lleva `kind` (stat = una cifra; bar, line, pie = primera columna la etiqueta y las demás números; table), `title` y `sql`: un SELECT estándar sobre la tabla `data` "
              "(SUM, AVG, COUNT, ROUND, GROUP BY, ORDER BY, LIMIT; sin funciones de fecha propias de un motor). Usa solo las columnas que existen, escritas igual, entre comillas dobles si llevan espacios o acentos.")
    w = obj({"kind": S(enum=_TIPOS), "title": S(), "sql": S()})
    if job.mode == "create":
        return Prompt("Crea el panel que se pide sobre la tabla `data` (abajo, sus columnas y primeras filas).\n" + reglas
                      + "\nPon de 4 a 7 elementos: primero 2 o 3 cifras clave (stat), después los gráficos y, si aporta, una tabla.\nDevuelve JSON: {title, widgets}.",
                      3000, obj({"title": S(), "widgets": arr(w, 3, 8)}), _muestra(job))
    actuales = "\n".join(f"[{i}] {x['kind']} · {x.get('title', '')} · {x['sql']}" for i, x in enumerate(job.content["widgets"], 1))
    return Prompt("Modifica el panel como se pide.\n" + reglas + "\nDevuelve JSON con `edits`: `action` (add, replace o delete), `n` (número del elemento; 0 en add) y `widget` completo.", 3000,
                  obj({"edits": arr(obj({"action": S(enum=["add", "replace", "delete"]), "n": {"type": "integer"}, "widget": w}, ["action", "n"]), 1, 12)}),
                  f"Elementos del panel:\n{actuales}\n\nTabla `data`:\n{_muestra(job)}")


def data_build(job: Job, text: str, truncated: bool) -> Built:
    from app.artifacts.kinds.data import MAX_WIDGETS
    d, c, probar = parse_json(text), job.content, job.extra["probe"]
    fallos: list[str] = []

    def widget(x: dict, usados: set[str], wid: str = "") -> dict | None:
        sql = str(x.get("sql") or "").strip().rstrip(";").strip()
        titulo = one_line(x.get("title"), 80) or "Gráfico"
        try:
            if not re.match(r"(?is)^(select|with)\b", sql) or len(sql) > 2000:
                raise ValueError("no es una consulta SELECT")
            r = probar(sql)
            if not r["data"]:
                raise ValueError("no devuelve filas")
            if x.get("kind") in ("bar", "line", "pie") and not any(isinstance(v, (int, float)) and not isinstance(v, bool) or re.match(r"^-?\d+(\.\d+)?$", str(v)) for v in r["data"][0][1:]):
                raise ValueError("un gráfico necesita la etiqueta en la primera columna y un número en la segunda")
        except ValueError as exc:
            fallos.append(f"«{titulo}» ({sql[:120]}): {str(exc)[:160]}")
            return None
        wid = wid or next(f"w{k}" for k in range(1, 999) if f"w{k}" not in usados)
        usados.add(wid)
        return {"id": wid, "kind": x.get("kind") if x.get("kind") in _TIPOS else "table", "title": titulo, "sql": sql}
    viejos = [] if job.mode == "create" else copy.deepcopy(c["widgets"])
    usados = {w["id"] for w in viejos}
    n = 0
    if job.mode == "create":
        nuevos = [w for x in items(d, "widgets") if (w := widget(x, usados))]
        n = len(nuevos)
    else:
        nuevos, fuera = list(viejos), set()
        for e in items(d, "edits"):
            k, x = integer(e.get("n")) or 0, e.get("widget") if isinstance(e.get("widget"), dict) else {}
            if e.get("action") == "delete" and 1 <= k <= len(viejos):
                fuera.add(viejos[k - 1]["id"])
                n += 1
            elif e.get("action") == "replace" and 1 <= k <= len(viejos):
                if (w := widget(x, usados, viejos[k - 1]["id"])):
                    nuevos[k - 1] = w
                    n += 1
            elif x and (w := widget(x, usados)):
                nuevos.append(w)
                n += 1
        nuevos = [w for w in nuevos if w["id"] not in fuera]
    if (fallos and not job.final) or not nuevos or not n:
        raise Retry("Hay consultas que fallan: " + "; ".join(fallos[:4]) + ". Corrígelas y devuelve el JSON completo." if fallos else "El panel no cambia. Devuelve al menos un gráfico.")
    return Built({**c, "widgets": nuevos[:MAX_WIDGETS]}, title=one_line(d.get("title"), 80), counts={"widgets": n},
                 notes=[{"code": "widgets_dropped", "n": len(fallos)}] if fallos else [])
