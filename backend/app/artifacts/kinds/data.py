"""data.py — ART-05: panel de datos local. Especificación declarativa de widgets; cada uno lleva su SQL (visible) y se calcula con
`agent.data_sql.run_query` (DuckDB en memoria, solo SELECT, sin red). El resultado se guarda aparte con la fecha de actualización."""
from __future__ import annotations

import datetime as _dt
import decimal
import math
import re
from pathlib import Path

from app.artifacts.kinds import Kind, register, safe_name
from app.environments import data_engine as E
from app.environments import design_system as D

KINDS = ("bar", "line", "pie", "table", "stat")
MAX_WIDGETS = 12


def _jsonable(v):
    if isinstance(v, decimal.Decimal):                               # SUM() de una columna DECIMAL: es una cifra, no un texto
        v = float(v)
    if isinstance(v, float) and not math.isfinite(v):
        return None
    if isinstance(v, (int, float, str, bool)) or v is None:
        return v
    if isinstance(v, (_dt.date, _dt.datetime)):
        return v.isoformat()
    return str(v)


class RefreshCancelled(Exception):
    pass


def refresh(content: dict, root: Path, *, cancel=None, on_progress=None, mcp_query=None) -> dict:
    """Ejecuta las consultas de todos los widgets. Un widget que falla devuelve su error y no tumba a los demás.
    `cancel` (threading.Event): se comprueba antes de cada widget; `on_progress(id, estado)`: «running» / «ok» / «error» (ART2-031).
    `mcp_query(source, widget)` → {columns, data, truncated}: ejecutor de fuentes `mcp:<id>` (provenance.make_mcp_query). Sin él, una fuente MCP
    NO se consulta (error claro por widget); nunca se salta la puerta de aprobación."""
    from app.agent.data_sql import run_query
    from app.execution.tools import ToolError
    now = _dt.datetime.now().astimezone().isoformat(timespec="seconds")
    dataset = _dataset(content, root)
    out = []
    for w in content["widgets"]:
        if cancel is not None and cancel.is_set():
            raise RefreshCancelled("actualización cancelada")
        if on_progress:
            on_progress(w["id"], "running")
        row = {"id": w["id"], "title": w.get("title", ""), "kind": w["kind"], "query": w["sql"], "source": content["source"], "updated_at": now}
        try:
            if str(content["source"]).startswith("mcp:"):
                if mcp_query is None:
                    raise ToolError("fuente MCP: este contexto no puede consultarla")
                from app.artifacts.provenance import ProvenanceError
                try:
                    r = mcp_query(content["source"], w)
                except ProvenanceError as exc:
                    raise ToolError(str(exc)) from exc
            else:
                r = run_query(root, content["source"], w["sql"], content.get("sheet"))
            row.update(columns=r["columns"][:25], rows=[[_jsonable(x) for x in rw] for rw in r["data"]], truncated=r["truncated"])
            if len(r.get("types") or []) == len(r["columns"]):
                row["types"] = r["types"][:25]
            if dataset:
                row.update(dataset_id=E.dataset_id(dataset["sha256"], content.get("sheet"), w["sql"]), sha256=E.result_sha(row["columns"], row["rows"]))
        except ToolError as exc:
            row.update(error=str(exc)[:240], columns=[], rows=[])
        out.append(row)
        if on_progress:
            on_progress(w["id"], "error" if row.get("error") else "ok")
    return {"updated_at": now, "widgets": out, **({"dataset": dataset} if dataset else {})}


def _dataset(content: dict, root: Path) -> dict | None:
    """Identidad del archivo consultado. Sin archivo (fuente MCP, ruta que ya no está o fuera del proyecto) no hay: el error lo da cada consulta."""
    from app.core.workspace import WorkspaceError, _resolve_inside
    if str(content["source"]).startswith("mcp:"):
        return None
    try:
        sha = E.file_sha(_resolve_inside(Path(root), content["source"]))
    except (WorkspaceError, OSError):
        return None
    return {"dataset_id": E.dataset_id(sha, content.get("sheet")), "sha256": sha, "file": content["source"], **({"sheet": content["sheet"]} if content.get("sheet") else {})}


def profile(root: Path, source: str, sheet: str | None = None) -> dict:
    """Perfil del archivo con el mismo motor aislado de las consultas."""
    from app.agent.data_sql import run_query
    from app.core.workspace import _resolve_inside
    q = lambda sql: run_query(root, source, sql, sheet, 30.0)          # noqa: E731
    primero = q("SELECT * FROM data LIMIT 1")                          # da el error claro (ruta, formato, tamaño) antes de leer el archivo entero
    return {**E.profile(q, E.file_sha(_resolve_inside(Path(root), source)), sheet=sheet), "source": source, "engine": primero.get("engine", "duckdb")}


class Data(Kind):
    name, label, formats = "data", "Panel de datos", ("json", "csv", "parquet", "py", "html")
    templates = {"vacio": {"source": "datos.csv", "widgets": [{"id": "w1", "kind": "table", "title": "Primeras filas", "sql": "SELECT * FROM data LIMIT 20"}]},
                 "empty": {"source": "", "widgets": []}}

    def validate(self, content) -> dict:
        if not isinstance(content, dict) or not isinstance(content.get("source"), str) or (not content["source"] and content.get("widgets")):
            raise ValueError("un panel de datos necesita «source» (CSV, Parquet, JSON o XLSX del proyecto)")
        if content["source"].startswith(("http://", "https://", "//")) or "://" in content["source"]:
            raise ValueError("«source» debe ser un archivo local del proyecto: este panel no usa la red")
        if content.get("theme") is not None:
            D.check_content(content["theme"])
        ws = content.get("widgets")
        if not isinstance(ws, list) or len(ws) > MAX_WIDGETS:
            raise ValueError(f"«widgets» es una lista de hasta {MAX_WIDGETS} elementos")
        seen = set()
        for w in ws:
            if not isinstance(w, dict) or not re.fullmatch(r"[A-Za-z0-9_-]{1,20}", str(w.get("id", ""))) or w["id"] in seen:
                raise ValueError("cada widget necesita un «id» único")
            seen.add(w["id"])
            if w.get("kind") not in KINDS:
                raise ValueError(f"widget {w['id']}: «kind» debe ser {', '.join(KINDS)}")
            if not isinstance(w.get("sql"), str) or not w["sql"].strip() or len(w["sql"]) > 2000:
                raise ValueError(f"widget {w['id']}: «sql» obligatorio (máx. 2000 caracteres)")
            if not re.match(r"^\s*(select|with)\b", w["sql"], re.I):
                raise ValueError(f"widget {w['id']}: solo consultas SELECT (el panel es de solo lectura)")
        return content

    def export(self, art: dict, fmt: str, directory: Path):
        self._check_fmt(fmt)
        import json
        cache = directory / "data_cache.json"
        res = json.loads(cache.read_text(encoding="utf-8")) if cache.exists() else {"widgets": []}
        if fmt == "json":
            return json.dumps({"spec": art["content"], "result": res}, ensure_ascii=False, indent=1).encode("utf-8"), "application/json", safe_name(art["title"], "json")
        from app.artifacts import export_fidelity
        lang = str(art["content"].get("lang") or "es")
        if fmt == "py":
            c = art["content"]
            if str(c["source"]).startswith("mcp:") or not c["source"]:
                raise ValueError("el cuaderno repite las consultas sobre un archivo del proyecto, y este panel no tiene uno")
            out = E.notebook(art["title"], c["source"], c["widgets"], sheet=c.get("sheet"), dataset=res.get("dataset")).encode("utf-8")
            return out, "text/x-python; charset=utf-8", safe_name(art["title"], "py")
        if fmt == "html":
            out = E.page(art["title"], art["content"]["source"], res, D.from_content(art["content"].get("theme")) or D.resolve(), lang=lang).encode("utf-8")
            export_fidelity.finish("data", art["content"], "html", out, warnings=_avisos(res))
            return out, "text/html; charset=utf-8", safe_name(art["title"], "html")
        if fmt == "parquet":
            return self._parquet(art, res)
        import csv
        import io
        buf = io.StringIO()
        w = csv.writer(buf)
        if not res["widgets"]:                           # antes salía un archivo de 0 bytes sin explicación
            w.writerow(["# Sin datos: pulsa «Actualizar» en el panel antes de exportar."])
        for wd in res["widgets"]:
            w.writerow([f"# {wd['title']} · {wd['query']} · {wd['updated_at']}"])
            w.writerow(wd["columns"])
            for r in wd["rows"]:
                w.writerow(["'" + c if isinstance(c, str) and c.startswith(("=", "+", "-", "@")) else c for c in r])     # sin inyección de fórmulas
        out = buf.getvalue().encode("utf-8")
        texts = [str(wd.get(k, "")) for wd in res["widgets"] for k in ("title",)] + [str(c) for wd in res["widgets"] for c in wd.get("columns", [])]
        export_fidelity.finish("data", art["content"], "csv", out, warnings=_avisos(res), extra_texts=texts)
        return out, "text/csv; charset=utf-8", safe_name(art["title"], "csv")

    @staticmethod
    def _parquet(art: dict, res: dict):
        """Un archivo por consulta: suelto si solo hay una, en un .zip si hay varias (cada una tiene sus columnas)."""
        import io
        import zipfile

        from app.agent.data_sql import rows_to_parquet
        from app.artifacts import export_fidelity
        from app.execution.tools import ToolError
        listos = [w for w in res["widgets"] if w.get("columns") and not w.get("error")]
        if not listos:
            raise ValueError("el panel no tiene datos calculados: actualízalo antes de exportar a Parquet")
        try:
            piezas = [(w, rows_to_parquet(w["columns"], w["rows"], w.get("types"))) for w in listos]
        except ToolError as exc:
            raise ValueError(str(exc)) from exc
        if len(piezas) == 1:
            out, mime, name = piezas[0][1], "application/vnd.apache.parquet", safe_name(art["title"], "parquet")
        else:
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
                for w, datos in piezas:
                    z.writestr(f"{w['id']}.parquet", datos)
            out, mime, name = buf.getvalue(), "application/zip", safe_name(art["title"], "zip")
        export_fidelity.finish("data", art["content"], "parquet", out, warnings=_avisos(res), check_text=False)
        return out, mime, name


def _avisos(res: dict) -> list[str]:
    if not res["widgets"]:
        return ["el panel no tiene datos refrescados: el archivo sale sin datos (actualiza el panel antes de exportar)"]
    return [f"«{w.get('title') or w['id']}» lleva solo las primeras {len(w['rows'])} filas" for w in res["widgets"] if w.get("truncated")]


register(Data())
