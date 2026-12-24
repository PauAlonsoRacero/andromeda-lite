"""typed_result.py — AND-56: resultados tipados con validación de negocio, genérico y sin dependencias.

Contrato de cada campo/celda: {"value": ..., "provenance": {"source", "locator"?, "quote"?} | null, "unknown": bool}
  · sin evidencia → «unknown: true» y value null (la ausencia de evidencia NO se rellena inventando);
  · un valor presente exige provenance (de dónde sale); un valor con unknown=true es contradictorio.
Validación en dos capas, SIEMPRE locales: (1) forma/tipos, (2) reglas cruzadas (fecha imposible, moneda incompatible, rango de fechas…).
La generación estructurada del backend (`json_schema()` → `format` de Ollama) es una ayuda opcional que NO sustituye al validador.
`run_with_repair`: como mucho DOS intentos (el 2.º con los errores exactos); si no valida, error RECUPERABLE (no se inventa nada).
LÍMITES: schema válido ≠ hecho verdadero; un plan que pasa la validación NO se ejecuta automáticamente (`auto_execute` siempre False).
Primer caso de uso: `TABLE_SPEC` (extracción de tabla) y `READONLY_PLAN_SPEC` (plan de solo lectura).
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date
from typing import Awaitable, Callable

MAX_ATTEMPTS = 2
KINDS = ("str", "number", "date", "money", "bool")
CURRENCIES = frozenset("EUR USD GBP CHF JPY CNY CAD AUD SEK NOK DKK PLN CZK MXN BRL INR".split())     # ISO 4217 (subconjunto habitual)


@dataclass(frozen=True)
class Cell:
    path: str
    kind: str
    value: object
    column: str = ""


@dataclass
class ResultSpec:
    name: str
    fields: dict[str, str]                                  # nombre → kind (los campos son obligatorios, pero pueden ser «unknown»)
    rules: tuple[Callable[[list[Cell]], list[str]], ...] = ()
    table: bool = False                                     # si True: `fields` son las columnas y los datos son {"rows": [ {col: celda} ]}
    extra_checks: tuple[Callable[[dict], list[str]], ...] = ()


@dataclass
class Outcome:
    ok: bool
    errors: list[str] = field(default_factory=list)
    data: dict | None = None
    attempts: int = 0
    recoverable: bool = True                                # un fallo de validación se puede corregir/rehacer; nunca se ejecuta nada
    auto_execute: bool = False                              # AND-56: pasar el validador NO autoriza ejecutar un plan


# ── capa 1: forma ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _parse_date(v) -> date | None:
    try:
        return date.fromisoformat(v) if isinstance(v, str) and len(v) == 10 else None
    except ValueError:
        return None


def _check_value(path: str, kind: str, v) -> list[str]:
    if kind == "str":
        return [] if isinstance(v, str) else [f"{path}: se esperaba texto"]
    if kind == "number":
        return [] if isinstance(v, (int, float)) and not isinstance(v, bool) else [f"{path}: se esperaba un número"]
    if kind == "bool":
        return [] if isinstance(v, bool) else [f"{path}: se esperaba verdadero/falso"]
    if kind == "date":
        return [] if _parse_date(v) else [f"{path}: fecha imposible o con formato distinto de AAAA-MM-DD ({v!r})"]
    if kind == "money":
        if not (isinstance(v, dict) and isinstance(v.get("amount"), (int, float)) and not isinstance(v.get("amount"), bool)):
            return [f"{path}: se esperaba {{amount, currency}}"]
        return [] if isinstance(v.get("currency"), str) and v["currency"] in CURRENCIES else [f"{path}: moneda desconocida {v.get('currency')!r}"]
    return [f"{path}: tipo {kind!r} no soportado"]


def check_cell(path: str, kind: str, cell) -> tuple[list[str], Cell | None]:
    if not isinstance(cell, dict) or "unknown" not in cell:
        return [f"{path}: debe ser {{value, provenance, unknown}}"], None
    unk, val, prov = bool(cell.get("unknown")), cell.get("value"), cell.get("provenance")
    if unk:
        return ([f"{path}: unknown=true pero trae un valor"] if val is not None else []), None
    if val is None:
        return [f"{path}: sin valor y sin marcar unknown (sin evidencia se declara unknown=true)"], None
    errs = _check_value(path, kind, val)
    if not (isinstance(prov, dict) and str(prov.get("source") or "").strip()):
        errs.append(f"{path}: falta provenance.source (de dónde sale el valor)")
    return errs, (None if errs else Cell(path, kind, val))


def _cells(spec: ResultSpec, data) -> tuple[list[str], list[Cell]]:
    errs: list[str] = []
    cells: list[Cell] = []
    if not isinstance(data, dict):
        return ["el resultado debe ser un objeto JSON"], cells
    if spec.table:
        rows = data.get("rows")
        if not isinstance(rows, list):
            return ["«rows» debe ser una lista"], cells
        for i, row in enumerate(rows):
            for col, kind in spec.fields.items():
                e, c = check_cell(f"rows[{i}].{col}", kind, (row or {}).get(col) if isinstance(row, dict) else None)
                errs += e
                if c:
                    cells.append(Cell(c.path, c.kind, c.value, col))
    else:
        for name, kind in spec.fields.items():
            e, c = check_cell(name, kind, data.get(name))
            errs += e
            if c:
                cells.append(Cell(c.path, c.kind, c.value, name))
    return errs, cells


# ── capa 2: reglas cruzadas ────────────────────────────────────────────────────────────────────────────────────────────
def rule_currency_consistent(cells: list[Cell]) -> list[str]:
    """Una misma columna/campo de dinero no mezcla monedas (no se convierte nada por el usuario)."""
    seen: dict[str, str] = {}
    out: list[str] = []
    for c in cells:
        if c.kind != "money":
            continue
        cur = c.value["currency"]
        if seen.setdefault(c.column, cur) != cur:
            out.append(f"{c.path}: moneda incompatible ({cur} frente a {seen[c.column]} en «{c.column}»)")
    return out


def rule_date_order(inicio: str, fin: str) -> Callable[[list[Cell]], list[str]]:
    """Cada fila (o el resultado) con ambas fechas debe cumplir inicio <= fin."""
    def rule(cells: list[Cell]) -> list[str]:
        por_fila: dict[str, dict[str, date]] = {}
        for c in cells:
            if c.kind == "date" and c.column in (inicio, fin):
                por_fila.setdefault(c.path.rsplit(".", 1)[0] if "." in c.path else "", {})[c.column] = _parse_date(c.value)
        return [f"{k or 'resultado'}: «{inicio}» posterior a «{fin}»" for k, d in por_fila.items()
                if inicio in d and fin in d and d[inicio] and d[fin] and d[inicio] > d[fin]]
    return rule


def validate(spec: ResultSpec, data) -> Outcome:
    errs, cells = _cells(spec, data)
    if not errs:                                            # las reglas cruzadas solo corren sobre celdas bien formadas
        for r in spec.rules:
            errs += r(cells)
        for x in spec.extra_checks:
            errs += x(data)
    return Outcome(ok=not errs, errors=errs, data=data if not errs else None)


def json_schema(spec: ResultSpec) -> dict:
    """Esquema para `format` de un backend con restricción (opcional; el validador local sigue siendo obligatorio)."""
    cell = {"type": "object", "required": ["value", "provenance", "unknown"], "additionalProperties": False,
            "properties": {"value": {}, "provenance": {"type": ["object", "null"]}, "unknown": {"type": "boolean"}}}
    props = {k: cell for k in spec.fields}
    if spec.table:
        return {"type": "object", "required": ["rows"], "additionalProperties": False,
                "properties": {"rows": {"type": "array", "items": {"type": "object", "required": list(props), "properties": props}}}}
    return {"type": "object", "required": list(props), "additionalProperties": False, "properties": props}


# ── bucle de reparación acotada ────────────────────────────────────────────────────────────────────────────────────────
def _parse(raw: str):
    t = (raw or "").strip().removeprefix("```json").removesuffix("```").strip()
    try:
        return json.loads(t), None
    except ValueError as exc:
        return None, f"JSON inválido: {exc}"


async def run_with_repair(model: Callable[[list[dict], dict], Awaitable], messages: list[dict], spec: ResultSpec, *,
                          constrained: bool = False) -> Outcome:
    """`model(messages, opts)` → {"content": str} | objeto con `.content`. `constrained` (de `backend_capabilities(b)["constrained"]
    ["supported"]`) solo añade `format`; sin soporte se usa únicamente el validador local. Máximo `MAX_ATTEMPTS` intentos."""
    msgs = list(messages)
    errs: list[str] = []
    for intento in range(1, MAX_ATTEMPTS + 1):
        r = await model(msgs, {"format": json_schema(spec)} if constrained else {})
        raw = r.get("content", "") if isinstance(r, dict) else getattr(r, "content", "")
        data, err = _parse(raw)
        out = Outcome(False, [err], None, intento) if err else validate(spec, data)
        out.attempts = intento
        if out.ok:
            return out
        errs = out.errors
        if intento < MAX_ATTEMPTS:
            msgs += [{"role": "assistant", "content": raw},
                     {"role": "user", "content": "El resultado no es válido:\n- " + "\n- ".join(errs[:15]) +
                      "\nCorrígelo. Si no hay evidencia de un dato, pon unknown=true y value=null; no lo inventes."}]
    return Outcome(False, errs, None, MAX_ATTEMPTS, recoverable=True)


# ── primer caso: extracción de tabla y plan de solo lectura ───────────────────────────────────────────────────────────
def table_spec(columns: dict[str, str], *, date_order: tuple[str, str] | None = None) -> ResultSpec:
    rules: list = [rule_currency_consistent]
    if date_order:
        rules.append(rule_date_order(*date_order))
    return ResultSpec("tabla", dict(columns), tuple(rules), table=True)


def _plan_readonly(data: dict) -> list[str]:
    steps = data.get("steps")
    if not isinstance(steps, list):
        return ["«steps» debe ser una lista"]
    out = []
    for i, s in enumerate(steps):
        if not isinstance(s, dict) or not str(s.get("action") or "").strip():
            out.append(f"steps[{i}]: falta «action»")
        elif s.get("read_only") is not True:
            out.append(f"steps[{i}]: un plan de solo lectura no admite pasos con efectos (read_only debe ser true)")
    return out


READONLY_PLAN_SPEC = ResultSpec("plan_solo_lectura", {"objective": "str"}, extra_checks=(_plan_readonly,))
