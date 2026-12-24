"""viz/databridge.py — los datos de un gráfico con `source` los calcula Andromeda, no el modelo.

El modelo declara archivo, columnas y agregación; aquí se escribe el SQL, se ejecuta con `agent.data_sql.run_query` (solo lectura, archivo
confinado, sin red) y se comprueba el resultado con una segunda consulta independiente. Si no cuadran, no hay gráfico.

Selección enlazada: `cube` agrega una sola vez por pares de columnas. Después la interfaz filtra ese cubo en memoria, así que mover la
selección no vuelve a leer el archivo, tenga mil filas o un millón.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import math
from pathlib import Path

from app.viz.schema import LIMITS, VizError, normalize

MAX_CELLS = 5000
_SQL_AGG = {"sum": "SUM({y})", "avg": "AVG({y})", "min": "MIN({y})", "max": "MAX({y})", "count": "COUNT({y})"}


def _query(root: Path, src: dict, sql: str, rows: int) -> dict:
    from app.agent.data_sql import run_query
    from app.execution.tools import ToolError
    try:
        return run_query(root, src["file"], sql, src.get("sheet"), max_rows=rows)
    except ToolError as exc:
        raise VizError(str(exc)) from exc


def _id(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _lit(v) -> str:
    return repr(v) if isinstance(v, (int, float)) else "'" + str(v).replace("'", "''") + "'"


def _columns(root: Path, src: dict) -> dict[str, str]:
    return {c.lower(): c for c in _query(root, src, "SELECT * FROM data LIMIT 1", 1)["columns"]}


def _col(cols: dict[str, str], name: str) -> str:
    """El nombre real de la columna. SQLite trata un identificador que no existe como texto, así que se comprueba antes."""
    if name.lower() not in cols:
        raise VizError(f"no existe la columna «{name}» (hay: {', '.join(list(cols.values())[:25])})")
    return _id(cols[name.lower()])


def _numeric(root: Path, src: dict, cols: dict[str, str]) -> None:
    """SQLite suma un texto como 0 y no avisa: una columna con texto se rechaza con los dos motores."""
    if src["agg"] != "count":
        y = _col(cols, src["y"])
        n = _query(root, src, f"SELECT COUNT(*) FROM data WHERE lower(typeof({y})) IN ('text', 'varchar')", 1)["data"][0][0]  # nosec B608 — como build_sql
        if n:
            raise VizError(f"«{src['y']}» tiene {n} valores de texto; no se puede calcular {src['agg']}")


def _where(src: dict, cols: dict[str, str], x: str) -> str:
    parts = [f"{x} IS NOT NULL"] + [f"{_col(cols, w['col'])} {w['op']} {_lit(w['value'])}" for w in src["where"]]
    return " AND ".join(parts)


def build_sql(src: dict, cols: dict[str, str], kind: str) -> str:
    x, y = _col(cols, src["x"]), _col(cols, src["y"]) if src["y"] else "*"
    order = "2 DESC, 1" if src.get("sort") == "value" or (kind == "pie" and src.get("sort") != "x") else "1"
    return f"SELECT {x} AS x, {_SQL_AGG[src['agg']].format(y=y)} AS y FROM data WHERE {_where(src, cols, x)} GROUP BY 1 ORDER BY {order}"  # nosec B608 — columnas comprobadas y escapadas; run_query solo admite un SELECT


def _label(v) -> str:
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    if isinstance(v, _dt.datetime) and v.time() == _dt.time():
        v = v.date()
    return str(v)


def _number(v) -> float | int | None:
    if v is None:
        return None
    if not isinstance(v, int):
        v = float(v)                                              # Decimal de DuckDB
        if not math.isfinite(v):
            raise VizError("la consulta da un valor que no es finito")
        if v.is_integer() and abs(v) < 2**53:
            v = int(v)
    return v


def lttb(values: list[float], n: int) -> list[int]:
    """Índices que conservan la forma de una serie larga (Largest Triangle Three Buckets). Siempre incluye el primero y el último."""
    m = len(values)
    if n >= m or n < 3:
        return list(range(m))
    keep, a, step = [0], 0, (m - 2) / (n - 2)
    for i in range(n - 2):
        lo, hi = int(i * step) + 1, int((i + 1) * step) + 1
        nxt = range(hi, min(int((i + 2) * step) + 1, m)) or range(m - 1, m)
        cx, cy = sum(nxt) / len(nxt), sum(values[j] for j in nxt) / len(nxt)
        a = max(range(lo, hi), key=lambda j, a=a, cx=cx, cy=cy: abs((a - cx) * (values[j] - values[a]) - (a - j) * (cy - values[a])))
        keep.append(a)
    return [*keep, m - 1]


def _check(root: Path, src: dict, cols: dict[str, str], values: list) -> dict:
    """Segunda consulta, sin agrupar: total o extremos del archivo frente a lo que se va a dibujar."""
    x, y = _col(cols, src["x"]), _col(cols, src["y"]) if src["y"] else "*"
    agg = src["agg"]
    ref = ("MIN({y}), MAX({y})" if agg == "avg" else _SQL_AGG[agg]).format(y=y)
    row = [_number(v) for v in _query(root, src, f"SELECT {ref} FROM data WHERE {_where(src, cols, x)}", 1)["data"][0]]  # nosec B608 — como build_sql
    if agg == "avg":
        tol = 1e-9 * max(1, abs(row[0]), abs(row[1]))
        ok = row[0] - tol <= min(values) and max(values) <= row[1] + tol
        return {"kind": "avg", "expected": row, "got": [min(values), max(values)], "ok": ok}
    got = {"min": min, "max": max}.get(agg, math.fsum)(values)
    return {"kind": agg, "expected": row[0], "got": got, "ok": math.isclose(row[0], got, rel_tol=1e-9, abs_tol=1e-9)}


def _sha(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest() if hasattr(hashlib, "file_digest") else hashlib.sha256(f.read()).hexdigest()


def resolve(spec: dict, root: Path) -> dict:
    """Rellena un gráfico con `source`. → {spec, provenance}. Lanza VizError si falta algo o si la comprobación no cuadra."""
    from app.core.workspace import WorkspaceError, _resolve_inside
    src = spec.get("source")
    if not src:
        raise VizError("el gráfico no declara un origen de datos")
    try:
        path = _resolve_inside(Path(root), src["file"])
    except WorkspaceError as exc:
        raise VizError(str(exc)) from exc
    cols = _columns(root, src)
    _numeric(root, src, cols)
    sql = build_sql(src, cols, spec["type"])
    r = _query(root, src, sql, MAX_CELLS)
    if r["truncated"]:
        raise VizError(f"«{src['x']}» tiene más de {MAX_CELLS} valores distintos; agrupa por otra columna")
    pairs = [(_label(a), _number(b)) for a, b in r["data"]]
    nulls = sum(b is None for _, b in pairs)
    pairs = [p for p in pairs if p[1] is not None]
    if not pairs:
        raise VizError("la consulta no devuelve datos")
    check = _check(root, src, cols, [v for _, v in pairs])
    if not check["ok"]:
        raise VizError(f"la comprobación no cuadra: {check['expected']} en el archivo y {check['got']} en el gráfico")
    total = len(pairs)
    if spec["type"] == "line":
        pairs = [pairs[i] for i in lttb([v for _, v in pairs], LIMITS["resolved"])]
    out = normalize({**spec, "labels": [a for a, _ in pairs], "series": [{"name": src["y"] or src["agg"], "values": [b for _, b in pairs]}]}, resolved=True)
    return {"spec": out, "provenance": {
        "file": src["file"], "sha256": _sha(path), "file_modified": _dt.datetime.fromtimestamp(path.stat().st_mtime).astimezone().isoformat(timespec="seconds"),
        "extracted_at": _dt.datetime.now().astimezone().isoformat(timespec="seconds"), "sql": sql, "engine": r.get("engine", "duckdb"),
        "filters": src["where"], "metric": f"{src['agg']}({src['y'] or '*'})", "groups": total, "drawn": len(pairs), "empty_groups": nulls, "check": check}}


def cube(sources: list[dict], root: Path) -> dict:
    """Agregados por pares (columna del gráfico i, columna del gráfico j) para que elegir un valor en uno filtre los demás.
    Los gráficos comparten archivo, hoja y filtros. → {pairs: {"i>j": [[valor_i, etiqueta_j, suma, cuenta, mín, máx], …]}}"""
    if not 2 <= len(sources) <= LIMITS["series"]:
        raise VizError("la selección enlazada necesita entre 2 y 6 gráficos")
    first = sources[0]
    if any((s["file"], s.get("sheet"), s["where"]) != (first["file"], first.get("sheet"), first["where"]) for s in sources):
        raise VizError("los gráficos no comparten archivo y filtros")
    cols, pairs = _columns(root, first), {}
    for s in sources:
        _numeric(root, s, cols)
    for j, b in enumerate(sources):
        y = _col(cols, b["y"]) if b["y"] else "*"
        full = f"SUM({y}), COUNT({y}), MIN({y}), MAX({y})" if b["agg"] != "count" else f"NULL, COUNT({y}), NULL, NULL"
        for i, a in enumerate(sources):
            if a["x"].lower() == b["x"].lower():
                continue
            xa, xb = _col(cols, a["x"]), _col(cols, b["x"])
            r = _query(root, first, f"SELECT {xa}, {xb}, {full} FROM data WHERE {_where(first, cols, xa)} AND {xb} IS NOT NULL GROUP BY 1, 2", MAX_CELLS)  # nosec B608 — como build_sql
            if r["truncated"]:
                raise VizError(f"«{a['x']}» y «{b['x']}» tienen demasiadas combinaciones para enlazarlos")
            pairs[f"{i}>{j}"] = [[_label(v[0]), _label(v[1]), *map(_number, v[2:])] for v in r["data"]]
    return {"pairs": pairs}
