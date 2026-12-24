"""data_engine.py — entorno de datos: perfil de un archivo, identidad del conjunto y las salidas que no son una imagen (cuaderno marimo, página interactiva).

La consulta la ejecuta quien llama (`query(sql) → {columns, types, data}`, el SELECT aislado de `agent.data_sql`): aquí no se abre ningún archivo.
Los identificadores salen de los bytes del archivo y de la consulta, así que dos personas con el mismo archivo ven el mismo `dataset_id`."""
from __future__ import annotations

import base64
import hashlib
import html as _html
import json
import math
import re
from collections.abc import Callable
from pathlib import Path

from app.environments import scene
from app.environments.color import mix, readable_on
from app.environments.data_page import SCRIPT
from app.environments.design_system import Style, css_tokens
from app.environments.layers import svg_from_board

READERS = {".csv": "read_csv", ".txt": "read_csv", ".tsv": "read_csv", ".parquet": "read_parquet", ".json": "read_json", ".jsonl": "read_json", ".ndjson": "read_json"}
CHARTS = ("bar", "line", "pie")
MAX_COLS = 60
_BLOCK = 20                                                     # columnas por consulta: SQLite admite 50 SELECT unidos y cada fila lleva el resumen de una
_NUM = re.compile(r"^(TINYINT|SMALLINT|INTEGER|BIGINT|HUGEINT|U\w*INT\w*|FLOAT|DOUBLE|REAL|DECIMAL.*|NUMERIC.*)$", re.I)
_DATE = re.compile(r"^(DATE|TIMESTAMP.*|DATETIME)$", re.I)
_ISO = re.compile(r"^\d{4}-\d{2}(-\d{2})?([ T]\d{2}:\d{2}.*)?$")
_CODE = re.compile(r"(^|[_\W])(id|c[oó]digo|code|cp|zip|tel[eé]fono|phone|a[nñ]o|year)($|[_\W])", re.I)


def ident(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def file_sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def dataset_id(sha256: str, sheet: str | None = None, sql: str | None = None) -> str:
    """Identidad de un conjunto (archivo y hoja) o, con `sql`, de lo que devuelve esa consulta sobre él."""
    raw = json.dumps([sha256, sheet or "", " ".join((sql or "").split())], ensure_ascii=False)
    return "ds_" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def result_sha(columns: list, rows: list) -> str:
    return hashlib.sha256(json.dumps([columns, rows], ensure_ascii=False, separators=(",", ":"), default=str).encode("utf-8")).hexdigest()


# ── perfil ───────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
def _number(v):
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if not math.isfinite(f) else int(f) if f == int(f) and abs(f) < 2 ** 53 else round(f, 6)


def _kind(tipo: str, low, high) -> str:
    if _NUM.match(tipo):
        return "number"
    if _DATE.match(tipo) or (_ISO.match(str(low or "")) and _ISO.match(str(high or ""))):
        return "date"
    return "bool" if tipo.upper() == "BOOLEAN" else "text"


def profile(query: Callable[[str], dict], sha256: str, *, sheet: str | None = None) -> dict:
    """Filas, columnas, tipos, vacíos, distintos, rango y media de cada columna; avisos de calidad y consultas propuestas."""
    muestra = query("SELECT * FROM data LIMIT 5")
    cols = [str(c) for c in muestra["columns"]]
    ver = cols[:MAX_COLS]
    resumen: list = []
    for i in range(0, len(ver), _BLOCK):
        partes = [f"SELECT {i + j} AS n, COUNT(*) AS filas, COUNT({q}) AS llenas, COUNT(DISTINCT {q}) AS distintos, CAST(MIN({q}) AS VARCHAR) AS menor, CAST(MAX({q}) AS VARCHAR) AS mayor, "  # nosec B608 — identificadores escapados por ident()
                  f"MIN(typeof({q})) AS tipo, MAX(typeof({q})) AS tipo2 FROM data" for j, c in enumerate(ver[i:i + _BLOCK]) for q in (f"CASE WHEN CAST({ident(c)} AS VARCHAR) <> '' THEN {ident(c)} END",)]
        resumen += query(" UNION ALL ".join(partes))["data"]
    resumen.sort(key=lambda r: r[0])
    filas = int(resumen[0][1]) if resumen else 0
    out = []
    for c, (_, _, llenas, distintos, low, high, t1, t2) in zip(ver, resumen, strict=True):
        tipo = _sql_type(t1, t2)
        k = _kind(tipo, low, high)
        out.append({"name": c, "type": tipo, "kind": k, "nulls": filas - int(llenas), "distinct": int(distintos),
                    "min": _number(low) if k == "number" else None if low is None else str(low)[:60], "max": _number(high) if k == "number" else None if high is None else str(high)[:60]})
    nums = [c for c in out if c["kind"] == "number"]
    for i in range(0, len(nums), _BLOCK):
        tramo = nums[i:i + _BLOCK]
        fila = query("SELECT " + ", ".join(f"AVG(CAST({ident(c['name'])} AS DOUBLE))" for c in tramo) + " FROM data")["data"][0]      # nosec B608 — identificadores escapados
        for c, v in zip(tramo, fila, strict=True):
            c["mean"] = _number(v)
    dup = filas - int(query("SELECT COUNT(*) FROM (SELECT DISTINCT * FROM data) AS u")["data"][0][0]) if filas else 0
    p = {"dataset_id": dataset_id(sha256, sheet), "sha256": sha256, "rows": filas, "columns": out, "total_columns": len(cols), "duplicates": dup,
         "sample": {"columns": cols[:25], "rows": [[None if v is None else str(v)[:80] for v in r[:25]] for r in muestra["data"]]}}
    return {**p, "warnings": quality(p), "suggested": suggest(p)}


def _sql_type(a, b) -> str:
    """DuckDB declara un tipo por columna; SQLite, uno por celda: mezcla de enteros y decimales es número, y con cualquier texto es texto."""
    alias = {"INTEGER": "BIGINT", "REAL": "DOUBLE", "TEXT": "VARCHAR", "NULL": "NULL"}
    if not any(str(x).islower() for x in (a, b)):
        return str(a)
    vistos = {alias.get(str(x).upper(), str(x).upper()) for x in (a, b)} - {"NULL"}
    return "VARCHAR" if "VARCHAR" in vistos else "DOUBLE" if "DOUBLE" in vistos else next(iter(vistos), "VARCHAR")


def quality(p: dict) -> list[dict]:
    """Avisos con código y cifras; el texto lo pone la interfaz en su idioma."""
    n, out = p["rows"], []
    if not n:
        return [{"code": "empty"}]
    if p["duplicates"]:
        out.append({"code": "duplicates", "count": p["duplicates"]})
    for c in p["columns"]:
        if c["nulls"] == n:
            out.append({"code": "all_empty", "column": c["name"]})
        elif c["nulls"] / n >= 0.05:
            out.append({"code": "nulls", "column": c["name"], "count": c["nulls"], "percent": round(100 * c["nulls"] / n)})
        elif c["distinct"] == 1 and n > 1:
            out.append({"code": "constant", "column": c["name"]})
    if p["total_columns"] > len(p["columns"]):
        out.append({"code": "columns_cut", "count": p["total_columns"] - len(p["columns"])})
    return out[:20]


def suggest(p: dict) -> list[dict]:
    """Panel de partida: total, evolución, reparto y detalle, solo con las columnas que lo permiten."""
    n = p["rows"]
    if not n:
        return []
    medidas = [c for c in p["columns"] if c["kind"] == "number" and c["distinct"] > 1 and not _CODE.search(c["name"])]
    grupos = sorted((c for c in p["columns"] if c["kind"] in ("text", "bool") and 2 <= c["distinct"] <= max(2, min(50, n // 2))), key=lambda c: c["distinct"])
    fechas = [c for c in p["columns"] if c["kind"] == "date" and c["distinct"] > 1]
    out, m = [], medidas[0] if medidas else None
    suma = f"SUM({ident(m['name'])})" if m else "COUNT(*)"
    que = m["name"] if m else "n"
    out.append({"kind": "stat", "title": que, "sql": f"SELECT {suma} AS {ident(que)} FROM data"})      # nosec B608 — identificadores escapados
    if fechas:
        f = fechas[0]
        corte = 10 if f["distinct"] <= 60 else 7
        clave = f"SUBSTR(CAST({ident(f['name'])} AS VARCHAR), 1, {corte})"
        out.append({"kind": "line", "title": f"{que} · {f['name']}", "sql": f"SELECT {clave} AS {ident(f['name'])}, {suma} AS {ident(que)} FROM data WHERE {ident(f['name'])} IS NOT NULL GROUP BY 1 ORDER BY 1 LIMIT 200"})      # nosec B608
    for g in grupos[:2]:
        out.append({"kind": "bar", "title": f"{que} · {g['name']}",
                    "sql": f"SELECT {ident(g['name'])}, {suma} AS {ident(que)} FROM data WHERE {ident(g['name'])} IS NOT NULL GROUP BY 1 ORDER BY 2 DESC LIMIT 12"})      # nosec B608
    out.append({"kind": "table", "title": "", "sql": "SELECT * FROM data LIMIT 20"})
    return [{"id": f"w{i + 1}", **w} for i, w in enumerate(out)]


# ── cuaderno marimo ──────────────────────────────────────────────────────────────────────────────────────────────────────────────
def notebook(title: str, source: str, widgets: list[dict], *, sheet: str | None = None, dataset: dict | None = None) -> str:
    """Un archivo de Python que marimo abre y que repite cada consulta sobre el archivo original. Es texto: aquí no se ejecuta."""
    ext = Path(source).suffix.lower()
    una = lambda s: " ".join(str(s).split())                    # noqa: E731 — nada del panel puede salir de su línea de comentario
    if ext in (".xlsx", ".xlsm"):
        carga = f"    con.register('data', pd.read_excel(FILE, sheet_name={(sheet or 0)!r}))\n"
        extra = " openpyxl"
    else:
        opc = ", delim='\\\\t'" if ext == ".tsv" else ""
        carga = f"    con.execute(\"CREATE VIEW data AS SELECT * FROM {READERS.get(ext, 'read_csv')}('\" + FILE.replace(\"'\", \"''\") + \"'{opc})\")\n"      # nosec B608 — el lector sale de READERS y la ruta la escribe quien abre el cuaderno
        extra = ""
    mark = {"bar": "mark_bar()", "line": "mark_line(point=True)", "pie": "mark_arc()"}
    cab = [f"# {una(title)} · exportado de Andromeda", f"# Origen: {una(source)}" + (f" · {dataset['dataset_id']} · SHA-256 {dataset['sha256']}" if dataset else "")]
    out = "\n".join(cab) + (f"\n# Abrir: pip install marimo duckdb pandas altair{extra} && marimo edit este_archivo.py\nimport marimo\n\napp = marimo.App(width=\"medium\")\n\n\n"
        "@app.cell\ndef _():\n    import altair as alt\n    import duckdb\n    import marimo as mo\n    import pandas as pd\n    return alt, duckdb, mo, pd\n\n\n"
        f"@app.cell\ndef _(mo):\n    mo.md({('# ' + una(title))!r})\n    return\n\n\n"
        f"@app.cell\ndef _(duckdb, pd):\n    FILE = {source!r}  # ruta desde la carpeta del proyecto\n    con = duckdb.connect()\n{carga}    return (con,)\n\n\n")
    for i, w in enumerate(widgets, 1):
        nombre = una(w.get("title") or w["id"])
        out += f"@app.cell\ndef _(con):\n    sql_{i} = {w['sql']!r}\n    df_{i} = con.execute(sql_{i}).df()\n    return df_{i}, sql_{i}\n\n\n"
        vista = [f"mo.md({('## ' + nombre)!r})"]
        cuerpo, usa = "", f"df_{i}, mo, sql_{i}"
        if w["kind"] in CHARTS:
            usa = f"alt, {usa}"
            # Nombres neutros para las columnas: Altair interpreta «.», «:» y «[» dentro de un nombre de campo.
            cuerpo = f"    _d = df_{i}.set_axis([f'c{{k}}' for k in range(df_{i}.shape[1])], axis=1)\n    _names = [str(c) for c in df_{i}.columns]\n"
            if w["kind"] == "pie":
                cuerpo += "    _fig = alt.Chart(_d).mark_arc().encode(theta=alt.Theta('c1', type='quantitative'), color=alt.Color('c0', type='nominal', title=_names[0]))\n"
            else:
                cuerpo += ("    _num = [c for c in _d.columns[1:] if pd.api.types.is_numeric_dtype(_d[c])]\n    _long = _d.melt('c0', value_vars=_num, var_name='serie', value_name='valor')\n"
                           "    _long['serie'] = _long['serie'].map(lambda c: _names[int(c[1:])])\n"
                           f"    _fig = alt.Chart(_long).{mark[w['kind']]}.encode(x=alt.X('c0', type='nominal', sort=None, title=_names[0]), y=alt.Y('valor', type='quantitative', title=''), color=alt.Color('serie', type='nominal', title=''))\n")
                usa += ", pd"
            vista.append("mo.ui.altair_chart(_fig)")
        vista += [f"mo.ui.table(df_{i})", f"mo.md('```sql\\n' + sql_{i} + '\\n```')"]
        out += f"@app.cell\ndef _({usa}):\n{cuerpo}    mo.vstack([{', '.join(vista)}])\n    return\n\n\n"
    return out + 'if __name__ == "__main__":\n    app.run()\n'


# ── página interactiva ───────────────────────────────────────────────────────────────────────────────────────────────────────────
def chart_of(w: dict) -> dict | None:
    """El gráfico de un resultado (primera columna, categorías; las numéricas, series), con lo que cabe leer; None si no hay cifras."""
    cols, rows = w.get("columns") or [], w.get("rows") or []
    nums = [j for j in range(1, len(cols)) if rows and all(r[j] is None or (isinstance(r[j], (int, float)) and not isinstance(r[j], bool)) for r in rows) and any(r[j] is not None for r in rows)][:6]
    if w.get("kind") not in CHARTS or not nums:
        return None
    usar = [r for r in rows if all(r[j] is not None for j in nums)]                                   # un hueco no es un cero: esa categoría no se dibuja (sigue en la tabla)
    usar = usar if w["kind"] == "line" else usar[:30]
    if w["kind"] == "pie":
        nums, usar = nums[:1], [r for r in usar if (r[nums[0]] or 0) > 0][:12]
    if not usar:
        return None
    return {"kind": w["kind"], "categories": [str("" if r[0] is None else r[0])[:60] for r in usar], "series": [{"name": str(cols[j])[:60], "values": [r[j] for r in usar]} for j in nums]}


_L = {"es": ("Buscar", "Consulta", "Actualizado", "Fuente", "filas", "Sin datos calculados", "se muestran las primeras"), "en": ("Search", "Query", "Updated", "Source", "rows", "No data computed yet", "showing the first"),
      "de": ("Suchen", "Abfrage", "Aktualisiert", "Quelle", "Zeilen", "Noch keine Daten berechnet", "angezeigt werden die ersten"), "fr": ("Rechercher", "Requête", "Mis à jour", "Source", "lignes", "Aucune donnée calculée", "affichage des premières"),
      "ca": ("Cerca", "Consulta", "Actualitzat", "Font", "files", "Sense dades calculades", "es mostren les primeres"), "zh": ("搜索", "查询", "更新时间", "来源", "行", "尚无计算数据", "仅显示前")}


def _exact(v, lang: str) -> str:
    """Cifra de una tabla: sin abreviar y sin puntos de millar (2026 puede ser un año)."""
    t = str(v) if isinstance(v, int) else f"{v:.4f}".rstrip("0").rstrip(".")
    return t if lang in ("en", "zh") else t.replace(".", ",")


def page(title: str, source: str, result: dict, st: Style, *, lang: str = "es") -> str:
    """Un único .html sin red: cada gráfico va dibujado (se ve sin JavaScript) y el guion, que solo corre si coincide su huella, añade cifras al pasar, series que se apagan, orden y búsqueda."""
    e = lambda s: _html.escape(str(s), quote=True)              # noqa: E731
    tx = _L.get(lang, _L["en"])
    c = st.colors
    piezas, datos = [], []
    for w in result.get("widgets") or []:
        g, rows, cols = chart_of(w), w.get("rows") or [], w.get("columns") or []
        cuerpo = ""
        if w.get("error") or not rows:
            cuerpo = f"<p class='nota'>{e(w.get('error') or tx[5])}</p>"
        elif w["kind"] == "stat":
            cuerpo = f"<p class='cifra'>{e(scene.fmt(rows[0][0], lang) if isinstance(rows[0][0], (int, float)) else rows[0][0])}</p>"
        elif g:
            cuerpo = f"<figure data-chart='{len(datos)}'>{svg_from_board(scene.chart_board(g, st, 760, 340, lang))}</figure>"
            datos.append(g)
        if rows and w["kind"] != "stat":
            num = [all(isinstance(r[j], (int, float)) or r[j] is None for r in rows) for j in range(len(cols))]
            celda = lambda v, k: f"<td{' class=n' if k else ''}{f' data-v={v!r}' if k and v is not None else ''}>{e('' if v is None else _exact(v, lang) if k else v)}</td>"      # noqa: E731
            tabla = ("<div class='tabla'><table><thead><tr>" + "".join(f"<th scope='col'{' class=n' if k else ''}>{e(x)}</th>" for x, k in zip(cols, num, strict=True)) + "</tr></thead><tbody>"
                     + "".join("<tr>" + "".join(celda(v, k) for v, k in zip(r, num, strict=True)) + "</tr>" for r in rows) + "</tbody></table></div>")
            corte = f"<p class='nota'>{e(tx[6])} {len(rows)} {e(tx[4])}</p>" if w.get("truncated") else ""
            cuerpo += (f"<details><summary>{len(rows)} {e(tx[4])}</summary>{tabla}{corte}</details>" if g else tabla + corte)
        ds = f" · {e(w['dataset_id'])}" if w.get("dataset_id") else ""
        titulo = f"<h2>{e(w['title'])}</h2>" if w.get("title") else ""
        piezas.append(f"<section class='{e(w['kind'])}'>{titulo}{cuerpo}<details class='sql'><summary>{e(tx[1])}{ds}</summary><pre>{e(w.get('query', ''))}</pre></details></section>")
    ds = result.get("dataset") or {}
    pie = " · ".join(x for x in (f"{tx[3]}: {source}", f"{tx[2]}: {str(result['updated_at'])[:16].replace('T', ' ')}" if result.get("updated_at") else "", f"SHA-256 {ds['sha256'][:16]}…" if ds.get("sha256") else "") if x)
    familia = lambda r: css_tokens(st)[f"--font-{r}"]            # noqa: E731
    css = (f"*{{box-sizing:border-box}}body{{margin:0;padding:clamp(16px,4vw,48px);background:{c['background']};color:{c['text']};font:16px/1.5 {familia('body')}}}main{{max-width:1120px;margin:auto}}"
           f"h1,h2{{font-family:{familia('heading')};line-height:1.2;text-wrap:balance}}h1{{font-size:32px;margin:0 0 24px}}h2{{font-size:18px;margin:0 0 12px}}"
           f".panel{{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,420px),1fr));gap:20px}}section{{background:{c['surface']};color:{readable_on(c['surface'], c['text'])};border-radius:12px;padding:20px;min-width:0}}"
           f"section.table{{grid-column:1/-1}}figure{{margin:0;position:relative}}figure svg{{width:100%;height:auto;display:block;border-radius:6px}}.cifra{{font:700 44px/1.1 {familia('heading')};margin:4px 0 12px}}"
           f".tabla{{overflow:auto;max-height:420px}}table{{border-collapse:collapse;width:100%;font-size:14px}}th,td{{padding:7px 10px;text-align:left;border-bottom:1px solid {mix(c['surface'], c['text'], 0.14)};white-space:nowrap}}"
           f"th{{position:sticky;top:0;background:{c['surface']}}}th button{{all:unset;cursor:pointer;font-weight:600}}th button:focus-visible,summary:focus-visible,.serie:focus-visible{{outline:2px solid {c['accent']};outline-offset:2px}}.n{{text-align:right;font-variant-numeric:tabular-nums}}"
           f"summary{{cursor:pointer;font-size:13px;margin-top:10px}}pre{{white-space:pre-wrap;overflow-wrap:anywhere;font-size:13px}}.nota,footer{{font-size:13px;overflow-wrap:anywhere}}footer{{margin-top:28px}}"
           f"input{{font:inherit;font-size:14px;padding:6px 10px;margin:0 0 10px;border:1px solid {mix(c['surface'], c['text'], 0.3)};border-radius:8px;background:{c['background']};color:{c['text']};max-width:100%}}"
           f".serie{{all:unset;cursor:pointer;font-size:13px;margin:8px 14px 0 0}}.serie[aria-pressed=false]{{opacity:.45;text-decoration:line-through}}.serie i{{display:inline-block;width:10px;height:10px;border-radius:3px;margin-right:6px}}"
           f".pista{{position:absolute;pointer-events:none;background:{c['text']};color:{c['background']};font-size:13px;padding:6px 9px;border-radius:7px;white-space:pre;transform:translate(-50%,-110%);z-index:2}}@media print{{input,.serie{{display:none}}}}")
    json_ = json.dumps({"charts": datos, "colors": {"bg": c["background"], "text": c["text"], "muted": c["muted"], "grid": mix(c["background"], c["text"], 0.14), "series": st.charts()}, "search": tx[0], "lang": lang},
                       ensure_ascii=False, allow_nan=False).replace("<", "\\u003c").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    huella = lambda s: "'sha256-" + base64.b64encode(hashlib.sha256(s.encode("utf-8")).digest()).decode() + "'"      # noqa: E731
    return (f"<!doctype html><html lang='{e(lang)}'><head><meta charset='utf-8'><meta http-equiv='Content-Security-Policy' content=\"default-src 'none'; img-src data:; style-src 'unsafe-inline'; script-src {huella(SCRIPT)}\">"
            f"<meta name='viewport' content='width=device-width,initial-scale=1'><title>{e(title)}</title><style>{css}</style></head><body><main><h1>{e(title)}</h1><div class='panel'>{''.join(piezas)}</div><footer>{e(pie)}</footer></main>"
            f"<script type='application/json' id='datos'>{json_}</script><script>{SCRIPT}</script></body></html>")
