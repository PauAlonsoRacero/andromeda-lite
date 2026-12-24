"""viz/export.py — sacar un gráfico del chat: PowerPoint y Excel con gráfico nativo, Word con imagen y tabla, CSV, cuaderno marimo y artefacto."""
from __future__ import annotations

import base64
import json
import tempfile
from pathlib import Path

from app.viz.schema import VizError

PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
FORMATS = {"pptx": PPTX, "xlsx": XLSX, "docx": DOCX, "csv": "text/csv; charset=utf-8", "py": "text/x-python; charset=utf-8"}
MAX_PNG = 5_000_000


def table(spec: dict) -> tuple[list[str], list[list]]:
    unit = f" ({spec['unit']})" if spec["unit"] else ""
    if spec["type"] == "scatter":
        return ["Serie", spec["xLabel"] or "x", (spec["yLabel"] or "y") + unit], [[s["name"], p["x"], p["y"]] for s in spec["series"] for p in s["points"]]
    head = [spec["xLabel"] or (spec.get("source") or {}).get("x") or "Elemento", *(s["name"] + unit for s in spec["series"])]
    band = spec.get("band")
    if band:
        head += [f"{band['kind']} inferior", f"{band['kind']} superior"]
    rows = [[lab, *(s["values"][i] for s in spec["series"]), *((band["lower"][i], band["upper"][i]) if band else ())] for i, lab in enumerate(spec["labels"])]
    return head, rows


def provenance_text(p: dict | None) -> str:
    if not p:
        return "Origen: cifras escritas en el chat."
    return (f"Origen: {p['file']} (SHA-256 {p['sha256'][:16]}…). Extraído: {p['extracted_at']}. Métrica: {p['metric']}. "
            f"Filtros: {json.dumps(p['filters'], ensure_ascii=False) if p['filters'] else 'ninguno'}. Consulta: {p['sql']}")


def _safe(c):
    return "'" + c if isinstance(c, str) and c[:1] in ("=", "+", "-", "@", "\t") else c


def notebook(spec: dict, prov: dict | None) -> str:
    """Cuaderno marimo: archivo Python normal. Con origen repite la consulta con DuckDB; sin él lleva los datos escritos."""
    head, rows = table(spec)
    if prov:
        ext = Path(prov["file"]).suffix.lower()
        reader = {".parquet": "read_parquet", ".json": "read_json", ".jsonl": "read_json", ".ndjson": "read_json", ".xlsx": "read_xlsx"}.get(ext, "read_csv")
        # `reader` sale de la lista cerrada de arriba y la consulta la ejecuta la persona en su cuaderno.
        data = (f"    con = duckdb.connect()\n    con.execute(\"CREATE VIEW data AS SELECT * FROM {reader}('\" + FILE.replace(\"'\", \"''\") + \"')\")\n"  # nosec B608
                "    df = con.execute(SQL).df()\n")
        const = f"    FILE = {prov['file']!r}  # ruta desde la carpeta del proyecto\n    SQL = {prov['sql']!r}\n"
        names = '["x", "y"]'
    else:
        data = "    df = pd.DataFrame(ROWS, columns=COLUMNS)\n"
        const = f"    COLUMNS = {head!r}\n    ROWS = {rows!r}\n"
        names = "list(df.columns)"
    mark = {"bar": "mark_bar", "line": "mark_line", "pie": "mark_arc", "scatter": "mark_circle"}[spec["type"]]
    if spec["type"] == "scatter":
        plot = f"    fig = alt.Chart(df).{mark}().encode(x=alt.X(cols[1], type='quantitative'), y=alt.Y(cols[2], type='quantitative'), color=alt.Color(cols[0], type='nominal'))\n"
    elif spec["type"] == "pie":
        plot = f"    fig = alt.Chart(df).{mark}().encode(theta=alt.Theta(cols[1], type='quantitative'), color=alt.Color(cols[0], type='nominal'))\n"
    else:
        plot = ("    long = df.melt(cols[0], var_name='serie', value_name='valor')\n"
                f"    fig = alt.Chart(long).{mark}().encode(x=alt.X(cols[0], type='nominal', sort=None), y=alt.Y('valor', type='quantitative'), color='serie:N')\n")
    # Nombres neutros para las columnas: Altair interpreta «.», «:» y «[» dentro de un nombre de campo.
    neutral = "    cols = [f'c{i}' for i in range(len(names))]\n    df = df.set_axis(cols, axis=1)\n"
    return (f"# {spec['title'] or 'Gráfico'} · exportado de Andromeda\n# {' '.join(provenance_text(prov).split())}\n"
            + "# Abrir: pip install marimo duckdb pandas altair && marimo edit este_archivo.py\nimport marimo\n\napp = marimo.App()\n\n\n@app.cell\ndef _():\n"
            "    import altair as alt\n    import duckdb\n    import marimo as mo\n    import pandas as pd\n    return alt, duckdb, mo, pd\n\n\n"
            f"@app.cell\ndef _(duckdb, pd):\n{const}{data}    names = {names}\n{neutral}    return cols, df, names\n\n\n"
            f"@app.cell\ndef _(alt, cols, df, mo):\n{plot}    mo.ui.altair_chart(fig.properties(title={spec['title']!r}))\n    return\n\n\n"
            "@app.cell\ndef _(df, mo):\n    mo.ui.table(df)\n    return\n\n\nif __name__ == \"__main__\":\n    app.run()\n")


def _pptx(spec: dict, prov: dict | None, out: Path) -> None:
    from app.docspec.pipeline.render import render_pptx
    if spec["type"] == "scatter" or len(spec["labels"]) > 20 or len(spec["series"]) > 5:
        raise VizError("PowerPoint admite barras, líneas y circular con hasta 20 categorías y 5 series; usa Excel o la imagen")
    title = (spec["title"] or "Gráfico") + (f" ({spec['unit']})" if spec["unit"] else "")
    render_pptx({"title": title, "slides": [{"layout": "chart", "title": title[:120], "notes": provenance_text(prov)[:2000],
                 "chart": {"kind": spec["type"], "categories": spec["labels"], "series": spec["series"]}}]}, out)


def _xlsx(spec: dict, prov: dict | None, out: Path) -> None:
    from app.docspec.pipeline.render import render_xlsx
    head, rows = table(spec)
    sheet = {"name": "Datos", "header": head, "rows": [[_safe(c) for c in r] for r in rows], "freeze_header": True}
    if spec["type"] in ("bar", "line"):
        sheet["chart"] = {"kind": spec["type"], "title": spec["title"] or "Gráfico", "x_col": 1, "y_cols": list(range(2, 2 + len(spec["series"])))}
    render_xlsx({"sheets": [sheet, {"name": "Procedencia", "rows": [[_safe(x)] for x in provenance_text(prov).split(". ")]}]}, out)


def _docx(spec: dict, prov: dict | None, out: Path, png: str | None) -> None:
    from app.docspec.pipeline.render import render_docx
    head, rows = table(spec)
    blocks = []
    if png:
        try:
            raw = base64.b64decode(png, validate=True)
        except ValueError as exc:
            raise VizError("imagen no válida") from exc
        if not raw.startswith(b"\x89PNG\r\n\x1a\n") or len(raw) > MAX_PNG:
            raise VizError("imagen no válida")
        (out.parent / "grafico.png").write_bytes(raw)
        blocks.append({"type": "image", "path": "grafico.png", "alt": spec["title"] or "Gráfico"})
    blocks += [{"type": "table", "header": head, "rows": rows}, {"type": "paragraph", "text": provenance_text(prov)}]
    render_docx({"title": spec["title"] or "Gráfico", "blocks": blocks}, out, base_dir=out.parent)


def export(spec: dict, fmt: str, prov: dict | None = None, png: str | None = None) -> bytes:
    if fmt not in FORMATS:
        raise VizError(f"formato desconocido (usa {', '.join(FORMATS)})")
    if not spec["series"]:
        raise VizError("el gráfico aún no tiene datos")
    if fmt == "py":
        return notebook(spec, prov).encode("utf-8")
    if fmt == "csv":
        import csv
        import io
        buf = io.StringIO()
        head, rows = table(spec)
        csv.writer(buf).writerows([[_safe(c) for c in r] for r in [head, *rows]])
        return ("\ufeff" + buf.getvalue()).encode("utf-8")
    with tempfile.TemporaryDirectory(prefix="andromeda-viz-") as tmp:
        out = Path(tmp) / f"grafico.{fmt}"
        if fmt == "docx":
            _docx(spec, prov, out, png)
        else:
            (_pptx if fmt == "pptx" else _xlsx)(spec, prov, out)
        return out.read_bytes()


def artifact(spec: dict, prov: dict | None) -> tuple[str, dict]:
    """(tipo, contenido) del artefacto. Con origen, un panel de datos que se puede actualizar; sin él, una hoja con las cifras."""
    if prov:
        content = {"source": prov["file"], "widgets": [{"id": "w1", "kind": spec["type"], "title": spec["title"] or prov["metric"], "sql": prov["sql"]}],
                   "viz": {"spec": spec, "provenance": prov}}
        if spec["source"].get("sheet"):
            content["sheet"] = spec["source"]["sheet"]
        return "data", content
    head, rows = table(spec)
    return "sheet", {"columns": len(head), "rows": [head, *([_safe(c) for c in r] for r in rows), [], [provenance_text(None)]]}
