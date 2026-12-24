"""viz/schema.py — contrato de un gráfico del chat (bloque ```chart), versión 5.

El mismo contrato lo valida la interfaz (`frontend/src/services/chartspec.js`). Los dos lados leen `tests/fixtures/viz/contrato.json`, así que
una diferencia entre Python y la interfaz hace fallar una prueba en vez de aparecer en la pantalla.

Reparar es solo sintaxis (vallas, comas finales, comentarios, nombres de Chart.js). Nunca se inventa, rellena ni convierte una cifra.
"""
from __future__ import annotations

import json
import math
import re

TYPES = ("bar", "line", "pie", "scatter")
AGGS = ("sum", "avg", "count", "min", "max")
OPS = ("=", "!=", "<", "<=", ">", ">=")
BANDS = ("ci95", "se", "pi95", "range")
ANNOTATIONS = ("event", "anomaly", "line", "target", "range")
LIMITS = {"chars": 20000, "title": 120, "name": 40, "unit": 16, "label": 40, "labels": 60, "series": 6, "points": 200, "slices": 12,
          "annotations": 8, "text": 80, "where": 6, "resolved": 400}
MAX_REPAIRS = 2


class VizError(ValueError):
    pass


def _clean(v, n: int) -> str:
    return re.sub(r"[\x00-\x1f\x7f]", " ", "" if v is None else str(v)).strip()[:n]


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _need(ok, msg: str) -> None:
    if not ok:
        raise VizError(msg)


# ── reparación (solo sintaxis) ──
def _outside_strings(text: str, fn) -> str:
    """Aplica `fn` a lo que queda fuera de las cadenas JSON: un título con «//» o «,]» no se toca."""
    return "".join(p if i % 2 else fn(p) for i, p in enumerate(re.split(r'("(?:[^"\\]|\\.)*")', text)))


def _fix_syntax(text: str) -> str:
    text = re.sub(r"^\s*```\w*\s*|\s*```\s*$", "", text)
    text = _outside_strings(text, lambda s: re.sub(r"/\*.*?\*/|//[^\n]*", "", s, flags=re.S))
    # La coma sobrante puede ir seguida de una cadena; por eso se mira el texto entero, saltando las cadenas.
    return re.sub(r'("(?:[^"\\]|\\.)*")|,(\s*[\]}])', lambda m: m[1] or m[2], text, flags=re.S)


def _fix_names(raw: dict) -> dict:
    """Nombres de Chart.js, lo que más escriben los modelos: {type, data:{labels, datasets:[{label, data}]}}."""
    out = dict(raw)
    data = out.get("data")
    if "series" not in out and isinstance(data, dict):
        out.pop("data")
        out.setdefault("labels", data.get("labels"))
        out["datasets"] = data.get("datasets")
    if "series" not in out and isinstance(out.get("datasets"), list):
        out["series"] = [{"name": s.get("label"), "points" if out.get("type") == "scatter" else "values": s.get("data")}
                         for s in out.pop("datasets") if isinstance(s, dict)]
    return out


def parse(text) -> tuple[dict, list[str]]:
    """→ (gráfico normalizado, reparaciones hechas). Lanza VizError con el motivo."""
    fixes: list[str] = []
    raw = text
    if isinstance(text, str):
        _need(text.strip(), "vacío")
        _need(len(text) <= LIMITS["chars"], "demasiado grande")
        try:
            raw = json.loads(text)
        except ValueError:
            try:
                raw = json.loads(_fix_syntax(text))
            except ValueError as exc:
                raise VizError("JSON no válido") from exc
            fixes.append("syntax")
    _need(isinstance(raw, dict), "se esperaba un objeto")
    named = _fix_names(raw)
    if named != raw:
        fixes.append("names")
    return normalize(named), fixes[:MAX_REPAIRS]


# ── validación ──
def _source(raw) -> dict:
    _need(isinstance(raw, dict), "origen no válido")
    file = raw.get("file")
    _need(isinstance(file, str) and file.strip() and len(file) <= 400 and "://" not in file and not file.startswith("//") and file.isprintable(), "origen sin archivo local")
    out = {"file": file.strip(), "x": _clean(raw.get("x"), 120), "y": _clean(raw.get("y"), 120), "agg": str(raw.get("agg") or "sum").lower(), "where": []}
    _need(out["x"], "origen sin columna x")
    _need(out["agg"] in AGGS, "agregación desconocida")
    _need(out["y"] or out["agg"] == "count", "origen sin columna y")
    if raw.get("sheet"):
        out["sheet"] = _clean(raw["sheet"], 31)
    if raw.get("sort") in ("x", "value"):
        out["sort"] = raw["sort"]
    where = raw.get("where") or []
    _need(isinstance(where, list) and len(where) <= LIMITS["where"], "filtros no válidos")
    for w in where:
        _need(isinstance(w, dict) and _clean(w.get("col"), 120) and w.get("op", "=") in OPS and (_num(w.get("value")) or isinstance(w.get("value"), str)), "filtro no válido")
        out["where"].append({"col": _clean(w["col"], 120), "op": w.get("op", "="), "value": w["value"] if _num(w["value"]) else w["value"][:200]})
    return out


def _annotations(raw, spec: dict) -> list[dict]:
    if raw is None:
        return []
    _need(isinstance(raw, list) and len(raw) <= LIMITS["annotations"], "anotaciones no válidas")
    _need(not raw or spec["type"] != "pie", "un circular no lleva anotaciones")
    out = []

    def place(v):
        if spec["type"] == "scatter":
            _need(_num(v), "anotación fuera del eje")
            return v
        v = _clean(v, LIMITS["label"])
        _need(not spec["labels"] or v in spec["labels"], "anotación fuera del eje")
        return v

    for a in raw:
        _need(isinstance(a, dict) and a.get("kind") in ANNOTATIONS, "anotación desconocida")
        k, text = a["kind"], _clean(a.get("text"), LIMITS["text"])
        _need(text, "anotación sin texto")
        if k in ("line", "target"):
            _need(_num(a.get("value")), "anotación sin valor")
            out.append({"kind": k, "value": a["value"], "text": text})
        elif k == "range":
            out.append({"kind": k, "from": place(a.get("from")), "to": place(a.get("to")), "text": text})
        else:
            out.append({"kind": k, "at": place(a.get("at")), "text": text})
    return out


def _band(raw, spec: dict) -> dict | None:
    if raw is None:
        return None
    _need(isinstance(raw, dict) and raw.get("kind") in BANDS, "banda sin nombre conocido")
    _need(spec["type"] == "line" and spec["series"], "la banda es solo para líneas")
    si, lo, hi = raw.get("series", 0), raw.get("lower"), raw.get("upper")
    _need(isinstance(si, int) and not isinstance(si, bool) and 0 <= si < len(spec["series"]), "banda sin serie")
    n = len(spec["labels"])
    _need(isinstance(lo, list) and isinstance(hi, list) and len(lo) == len(hi) == n and all(map(_num, lo + hi)), "la banda no coincide con las etiquetas")
    _need(all(a <= b for a, b in zip(lo, hi, strict=True)), "banda invertida")
    return {"kind": raw["kind"], "series": si, "lower": list(lo), "upper": list(hi)}


def normalize(raw: dict, *, resolved: bool = False) -> dict:
    """`resolved`: los datos salen de una consulta de Andromeda, no del modelo; una línea admite más puntos."""
    kind = str(raw.get("type") or "").lower()
    _need(kind in TYPES, "tipo desconocido")
    spec = {"type": kind, "title": _clean(raw.get("title"), LIMITS["title"]), "unit": _clean(raw.get("unit"), LIMITS["unit"]),
            "xUnit": _clean(raw.get("xUnit"), LIMITS["unit"]), "xLabel": _clean(raw.get("xLabel"), LIMITS["name"]),
            "yLabel": _clean(raw.get("yLabel"), LIMITS["name"]), "labels": [], "series": []}
    if raw.get("source") is not None:
        _need(kind != "scatter", "un gráfico con origen es de barras, líneas o circular")
        spec["source"] = _source(raw["source"])
    series = raw.get("series")
    if spec.get("source") and not series:                       # aún sin datos: los pone databridge cuando la persona los pide
        spec["annotations"] = _annotations(raw.get("annotations"), spec)
        _need(raw.get("band") is None, "la banda necesita datos")
        return spec
    _need(isinstance(series, list) and series, "faltan series")
    _need(len(series) <= LIMITS["series"], "demasiadas series")
    if kind == "scatter":
        for i, s in enumerate(series):
            pts = s.get("points") if isinstance(s, dict) else None
            _need(isinstance(pts, list) and pts, "serie sin puntos")
            _need(len(pts) <= LIMITS["points"], "demasiados puntos")
            _need(all(isinstance(p, dict) and _num(p.get("x")) and _num(p.get("y")) for p in pts), "punto no numérico")
            spec["series"].append({"name": _clean(s.get("name"), LIMITS["name"]) or f"S{i + 1}", "points": [{"x": p["x"], "y": p["y"]} for p in pts]})
    else:
        labels = raw.get("labels")
        _need(isinstance(labels, list) and labels, "faltan etiquetas")
        top = LIMITS["slices"] if kind == "pie" else LIMITS["resolved"] if resolved and kind == "line" else LIMITS["labels"]
        _need(len(labels) <= top, "demasiadas etiquetas")
        spec["labels"] = [_clean(x, LIMITS["label"]) for x in labels]
        _need(kind != "line" or len(labels) >= 2, "una línea necesita 2 puntos")
        _need(kind != "pie" or len(series) == 1, "un gráfico circular tiene una sola serie")
        for i, s in enumerate(series):
            vals = s.get("values") if isinstance(s, dict) else None
            _need(isinstance(vals, list) and len(vals) == len(labels), "los valores no coinciden con las etiquetas")
            _need(all(map(_num, vals)), "valor no numérico")
            _need(kind != "pie" or min(vals) >= 0, "valores negativos en un circular")
            spec["series"].append({"name": _clean(s.get("name"), LIMITS["name"]) or f"S{i + 1}", "values": list(vals)})
        _need(kind != "pie" or sum(spec["series"][0]["values"]) > 0, "suma cero")
    spec["annotations"] = _annotations(raw.get("annotations"), spec)
    band = _band(raw.get("band"), spec)
    if band:
        spec["band"] = band
    return spec


# ── avisos de lectura ──
def lint(spec: dict) -> list[str]:
    """Códigos de aviso (los mismos que `chartspec.js`). No bloquean: el gráfico se dibuja y el aviso se ve debajo."""
    out, k = [], spec["type"]
    if not spec["title"]:
        out.append("no_title")
    if not spec["unit"] and not spec["yLabel"] and k != "pie":
        out.append("no_unit")
    if k == "scatter" and not (spec["xLabel"] and spec["yLabel"]):
        out.append("no_axes")
    if len(spec["series"]) > 5:
        out.append("many_series")
    if k == "pie" and len(spec["labels"]) > 6:
        out.append("many_slices")
    if k == "bar" and len(spec["labels"]) * max(1, len(spec["series"])) > 40:
        out.append("dense")
    return out
