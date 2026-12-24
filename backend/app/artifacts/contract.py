"""contract.py — contrato ESTRICTO de operaciones tipadas por entorno y reparador determinista de parches (1.2).

Cada entorno tiene unas pocas operaciones con nombre claro (`insert_block`, `add_slide`, `set_formula`, `align`…) descritas con modelos
Pydantic que RECHAZAN campos de más y tipos equivocados. `expand` las traduce a las operaciones de siempre (`set/add/remove` con ruta)
sobre el contenido actual, en orden y viendo el efecto de las anteriores; el almacén las aplica todas o ninguna y valida el resultado.

Reparador (`prepare`), solo para lo que escribe el modelo: prueba el parche EN SECO; si falla, hace como mucho dos pasadas deterministas
(forma del JSON y luego significado: alias, rutas, tipos evidentes) y vuelve a probar. No inventa texto ni completa contenido truncado: si
tras las dos pasadas sigue sin valer, se devuelve el error ORIGINAL y el lienzo no se toca."""
from __future__ import annotations

import copy
import json
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from app.artifacts import kinds as _kinds
from app.artifacts import patch as _patch

MAX_REPAIRS = 2
BASE_OPS = _patch.OPS


class _Op(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, populate_by_name=True)
    op: str


Index = Field(ge=0, le=5000)


# ── Documento ──
class InsertBlock(_Op):
    op: Literal["insert_block"]
    block: dict[str, Any]
    after: str | None = None
    index: int | None = Field(None, ge=0, le=5000)


class _BlockRef(_Op):
    id: str | None = None
    index: int | None = Field(None, ge=0, le=5000)

    @model_validator(mode="after")
    def _uno(self):
        if (self.id is None) == (self.index is None):
            raise ValueError("indica «id» o «index» (uno de los dos)")
        return self


class UpdateBlock(_BlockRef):
    op: Literal["update_block"]
    fields: dict[str, Any] = Field(min_length=1)


class DeleteBlock(_BlockRef):
    op: Literal["delete_block"]


class ReorderBlock(_BlockRef):
    op: Literal["reorder"]
    to: int = Index


# ── Presentación ──
class AddSlide(_Op):
    op: Literal["add_slide"]
    slide: dict[str, Any]
    index: int | None = Field(None, ge=0, le=5000)


class UpdateSlide(_Op):
    op: Literal["update_slide"]
    index: int = Index
    fields: dict[str, Any] = Field(min_length=1)


class DeleteSlide(_Op):
    op: Literal["delete_slide"]
    index: int = Index


class ReorderSlide(_Op):
    op: Literal["reorder"]
    index: int = Index
    to: int = Index


class SetNotes(_Op):
    op: Literal["set_notes"]
    index: int = Index
    notes: str = Field(max_length=2000)


# ── Hoja ──
class SetCell(_Op):
    op: Literal["set_cell"]
    ref: str
    value: str | int | float | bool | None


class SetFormula(_Op):
    op: Literal["set_formula"]
    ref: str
    formula: str = Field(min_length=2, max_length=2000)


class AddRow(_Op):
    op: Literal["add_row"]
    sheet: str | None = None
    before: int | None = Field(None, ge=1, le=500)                 # número de fila como se ve en la hoja; sin él, tras la última con datos
    values: list[str | int | float | bool | None] = Field(default_factory=list, max_length=26)


class RangeStyle(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    bg: str | None = None
    color: str | None = None
    bold: bool | None = None


class FormatRange(_Op):
    op: Literal["format_range"]
    range: str
    style: RangeStyle


# ── Diseño ──
class AddLayer(_Op):
    op: Literal["add_node"]
    artboard: str | None = None
    node: dict[str, Any]
    index: int | None = Field(None, ge=0, le=5000)


class UpdateLayer(_Op):
    op: Literal["update_node"]
    artboard: str | None = None
    id: str
    fields: dict[str, Any] = Field(min_length=1)


class DeleteLayer(_Op):
    op: Literal["delete_node"]
    artboard: str | None = None
    id: str


class LayerStyle(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    fill: str | None = None
    stroke: str | None = None
    color: str | None = None
    strokeWidth: int | float | None = None
    radius: int | float | None = None
    opacity: int | float | None = None
    fontSize: int | float | None = None
    fontWeight: Literal["normal", "bold"] | None = None
    align: Literal["left", "center", "right"] | None = None
    font: Literal["sans", "serif", "mono"] | None = None


class UpdateStyle(_Op):
    op: Literal["update_style"]
    artboard: str | None = None
    ids: list[str] = Field(min_length=1, max_length=200)
    style: LayerStyle


class Align(_Op):
    op: Literal["align"]
    artboard: str | None = None
    ids: list[str] = Field(min_length=1, max_length=200)
    edge: Literal["left", "center", "right", "top", "middle", "bottom"]


# ── Pizarra ──
class AddNote(_Op):
    op: Literal["add_node"]
    node: dict[str, Any]


class UpdateNote(_Op):
    op: Literal["update_node"]
    id: str
    fields: dict[str, Any] = Field(min_length=1)


class DeleteNote(_Op):
    op: Literal["delete_node"]
    id: str


class GroupNotes(_Op):
    op: Literal["group"]
    ids: list[str] = Field(min_length=1, max_length=500)
    label: str = Field(max_length=80)
    color: str | None = None


# ── Datos ──
class AddWidget(_Op):
    op: Literal["add_widget"]
    widget: dict[str, Any]


class UpdateWidget(_Op):
    op: Literal["update_widget"]
    id: str
    fields: dict[str, Any] = Field(min_length=1)


class RemoveWidget(_Op):
    op: Literal["remove_widget"]
    id: str


# ── Página ──
class SetHtml(_Op):
    op: Literal["set_html"]
    html: str = Field(min_length=1)


class ReplaceText(_Op):
    op: Literal["replace_text"]
    find: str = Field(min_length=1)
    replace: str


MODELS: dict[str, dict[str, type[_Op]]] = {
    "docs": {"insert_block": InsertBlock, "update_block": UpdateBlock, "delete_block": DeleteBlock, "reorder": ReorderBlock},
    "slides": {"add_slide": AddSlide, "update_slide": UpdateSlide, "delete_slide": DeleteSlide, "reorder": ReorderSlide, "set_notes": SetNotes},
    "sheet": {"set_cell": SetCell, "set_formula": SetFormula, "add_row": AddRow, "format_range": FormatRange},
    "design": {"add_node": AddLayer, "update_node": UpdateLayer, "delete_node": DeleteLayer, "update_style": UpdateStyle, "align": Align},
    "whiteboard": {"add_node": AddNote, "update_node": UpdateNote, "delete_node": DeleteNote, "group": GroupNotes},
    "data": {"add_widget": AddWidget, "update_widget": UpdateWidget, "remove_widget": RemoveWidget},
    "page": {"set_html": SetHtml, "replace_text": ReplaceText},
}

DOC = {
    "docs": "insert_block {block,after?|index?}; update_block {id|index,fields}; delete_block {id|index}; reorder {id|index,to}",
    "slides": "add_slide {slide,index?}; update_slide {index,fields}; delete_slide {index}; reorder {index,to}; set_notes {index,notes}",
    "sheet": "set_cell {ref,value}; set_formula {ref,formula}; add_row {values,before?,sheet?}; format_range {range,style:{bg,color,bold}}",
    "design": "add_node {node,artboard?}; update_node {id,fields}; delete_node {id}; update_style {ids,style}; align {ids,edge}",
    "whiteboard": "add_node {node}; update_node {id,fields}; delete_node {id}; group {ids,label}",
    "data": "add_widget {widget}; update_widget {id,fields}; remove_widget {id}",
    "page": "set_html {html}; replace_text {find,replace}",
}


def is_typed(kind: str, op) -> bool:
    return isinstance(op, dict) and isinstance(op.get("op"), str) and op["op"] in MODELS.get(kind, {})


def parse(kind: str, op: dict) -> _Op:
    """Valida UNA operación tipada. ValueError con el campo exacto si no cumple el contrato."""
    try:
        return MODELS[kind][op["op"]].model_validate(op)
    except ValidationError as exc:
        partes = []
        for e in exc.errors()[:3]:
            donde = ".".join(str(x) for x in e["loc"]) or "operación"
            motivo = {"missing": "falta", "extra_forbidden": "no existe en el contrato"}.get(e["type"], str(e["msg"]).removeprefix("Value error, "))
            partes.append(f"«{donde}» {motivo}")
        raise ValueError(f"{op['op']}: " + "; ".join(partes)) from exc


# ── traducción a operaciones base ─────────────────────────────────────────────────────────────────────────────────
def _set(path: str, value) -> dict:
    return {"op": "set", "path": path, "value": value}


def _add(path: str, value) -> dict:
    return {"op": "add", "path": path, "value": value}


def _remove(path: str) -> dict:
    return {"op": "remove", "path": path}


def _fields(path: str, current: dict, fields: dict) -> list[dict]:
    """Un campo a None se quita; el resto se pone (exista o no)."""
    if "id" in fields and fields["id"] != current.get("id"):
        raise ValueError("el «id» no se cambia")
    out = []
    for k, v in fields.items():
        ruta = f"{path}/{str(k).replace('~', '~0').replace('/', '~1')}"
        if v is None:
            if k in current:
                out.append(_remove(ruta))
        else:
            out.append(_add(ruta, v))
    return out


def _at(items: list, i: int, que: str) -> int:
    if not 0 <= i < len(items):
        raise ValueError(f"{que} {i} no existe (hay {len(items)}, desde 0)")
    return i


def _by_id(items: list, wanted: str, que: str) -> int:
    for i, x in enumerate(items):
        if isinstance(x, dict) and x.get("id") == wanted:
            return i
    raise ValueError(f"{que} «{wanted}» no existe")


def _free_id(items: list, prefix: str) -> str:
    used = {x.get("id") for x in items if isinstance(x, dict)}
    n = len(items) + 1
    while f"{prefix}{n}" in used:
        n += 1
    return f"{prefix}{n}"


def _move(path: str, items: list, a: int, b: int, que: str) -> list[dict]:
    _at(items, a, que)
    _at(items, b, que)
    return [] if a == b else [_remove(f"{path}/{a}"), _add(f"{path}/{b}", items[a])]


def _docs(c: dict, o) -> list[dict]:
    blocks = c["blocks"]
    if isinstance(o, InsertBlock):
        if o.after is not None and o.index is not None:
            raise ValueError("insert_block: usa «after» o «index», no los dos")
        if o.after in ("start", "end"):
            pos = 0 if o.after == "start" else len(blocks)
        elif o.after is not None:
            pos = _by_id(blocks, o.after, "el bloque") + 1
        else:
            pos = len(blocks) if o.index is None else o.index
        if pos > len(blocks):
            raise ValueError(f"insert_block: posición {pos} fuera del documento (hay {len(blocks)} bloques)")
        return [_add(f"/blocks/{pos}", o.block)]
    i = _at(blocks, o.index, "el bloque") if o.id is None else _by_id(blocks, o.id, "el bloque")
    if isinstance(o, UpdateBlock):
        return _fields(f"/blocks/{i}", blocks[i], o.fields)
    if isinstance(o, DeleteBlock):
        return [_remove(f"/blocks/{i}")]
    return _move("/blocks", blocks, i, o.to, "el bloque")


def _slides(c: dict, o) -> list[dict]:
    slides = c["slides"]
    if isinstance(o, AddSlide):
        pos = len(slides) if o.index is None else o.index
        if pos > len(slides):
            raise ValueError(f"add_slide: posición {pos} fuera de la presentación (hay {len(slides)})")
        return [_add(f"/slides/{pos}", o.slide)]
    i = _at(slides, o.index, "la diapositiva")
    if isinstance(o, UpdateSlide):
        return _fields(f"/slides/{i}", slides[i], o.fields)
    if isinstance(o, DeleteSlide):
        return [_remove(f"/slides/{i}")]
    if isinstance(o, SetNotes):
        return [_add(f"/slides/{i}/notes", o.notes)]
    return _move("/slides", slides, i, o.to, "la diapositiva")


def _sheet(c: dict, o) -> list[dict]:
    from app.artifacts import sheet_engine as E
    from app.artifacts.kinds import sheet as K
    if isinstance(o, SetCell):
        return [{"op": "cell_set", "ref": o.ref, "value": o.value}]
    if isinstance(o, SetFormula):
        f = o.formula.strip()
        f = f if f.startswith("=") else "=" + f
        name, _ = K._split_ref(o.ref)
        nombres = [s["name"] for s in E.sheets_of(c)]
        if not E.formula_supported(f, nombres):
            raise ValueError(f"set_formula: «{f[:80]}» no es una fórmula que la hoja sepa calcular")
        return [{"op": "cell_set", "ref": o.ref, "value": f}]
    if isinstance(o, FormatRange):
        name, rng = K._split_ref(o.range)
        si = K._cf_ops_sheet(c, name)
        E.parse_range(rng)
        estilo = {k: v for k, v in o.style.model_dump().items() if v is not None}
        if not estilo:
            raise ValueError("format_range: «style» necesita bg, color o bold")
        reglas = [r for r in E.sheets_of(c)[si].get("cf") or [] if not (r.get("range") == rng and r.get("op") in ("empty", "not_empty"))]
        # Formato fijo = dos reglas declarativas (con y sin contenido): la hoja, el XLSX y el JSON ya las entienden.
        nuevas = [{"range": rng, "op": "not_empty", "style": estilo}] + ([{"range": rng, "op": "empty", "style": {"bg": estilo["bg"]}}] if "bg" in estilo else [])
        return [{"op": "cf_set", "sheet": E.sheets_of(c)[si]["name"], "rules": reglas + nuevas}]
    si = K._cf_ops_sheet(c, o.sheet)
    v2 = E.is_v2(c)
    hoja = c["sheets"][si] if v2 else c
    base = f"/sheets/{si}" if v2 else ""
    if len(o.values) > hoja["columns"]:
        raise ValueError(f"add_row: {len(o.values)} valores y la hoja tiene {hoja['columns']} columnas")
    fila = list(o.values) + [""] * (hoja["columns"] - len(o.values))
    con_datos = max((i + 1 for i, r in enumerate(hoja["rows"]) if any(v not in (None, "") for v in r)), default=0)
    if o.before is None or o.before > con_datos:                    # al final: no desplaza nada
        pos = con_datos if o.before is None else o.before - 1
        if pos >= E.MAX_ROWS:
            raise ValueError(f"add_row: la hoja admite {E.MAX_ROWS} filas")
        relleno = [_add(f"{base}/rows/-", [""] * hoja["columns"]) for _ in range(pos - len(hoja["rows"]))]
        return relleno + [_set(f"{base}/rows/{pos}", fila) if pos < len(hoja["rows"]) else _add(f"{base}/rows/-", fila)]
    if len(hoja["rows"]) >= E.MAX_ROWS:
        if any(v not in (None, "") for v in hoja["rows"][-1]):
            raise ValueError(f"add_row: la hoja admite {E.MAX_ROWS} filas")
        out = [_remove(f"{base}/rows/{len(hoja['rows']) - 1}")]
    else:
        out = []
    at = o.before - 1
    nombre = E.sheets_of(c)[si]["name"]
    for sj, s in enumerate(E.sheets_of(c)):                         # las fórmulas que miraban más abajo siguen mirando a su dato
        b = f"/sheets/{sj}" if v2 else ""
        for r, row in enumerate(s["rows"]):
            nueva = [E.shift_rows_in(v, nombre, at, own=sj == si) if isinstance(v, str) and v.startswith("=") else v for v in row]
            if nueva != row:
                out.append(_set(f"{b}/rows/{r}", nueva))
    if hoja.get("cf"):
        reglas = []
        for regla in hoja["cf"]:
            r1, c1, r2, c2 = E.parse_range(regla["range"])
            r1, r2 = (min(x + (x >= at), E.MAX_ROWS - 1) for x in (r1, r2))
            reglas.append({**regla, "range": f"{E.col_name(c1)}{r1 + 1}:{E.col_name(c2)}{r2 + 1}"})
        out.append(_set(f"{base}/cf", reglas))
    from app.environments.sheets_engine import shift
    out += [_set(f"{base}/{k}", v) for k, v in shift(hoja, at + 1).items()]
    return out + [_add(f"{base}/rows/{at}", fila)]


def _artboard(c: dict, aid: str | None) -> int:
    boards = c["artboards"]
    if aid is not None:
        i = _by_id(boards, aid, "el artboard")
    elif len(boards) == 1:
        i = 0
    else:
        raise ValueError("indica «artboard»: el diseño tiene varios")
    if "layers" not in boards[i]:
        raise ValueError(f"el artboard «{boards[i]['id']}» no tiene capas: usa edit_element")
    return i


_LAYER_DEFAULTS = {"text": {"w": 400, "h": 80, "text": "", "fontSize": 32, "color": "#212529"}, "line": {"w": 200, "h": 0, "stroke": "#212529", "strokeWidth": 2}}


def _design(c: dict, o) -> list[dict]:
    i = _artboard(c, o.artboard)
    board = c["artboards"][i]
    layers, base = board["layers"], f"/artboards/{i}/layers"
    if isinstance(o, AddLayer):
        n = {"x": 40, "y": 40, **_LAYER_DEFAULTS.get(o.node.get("type"), {"w": 200, "h": 120}), **o.node}
        n.setdefault("id", _free_id(layers, "c"))
        if n.get("type") in ("rect", "ellipse"):
            n.setdefault("fill", "#dbe4ff")
        pos = len(layers) if o.index is None else min(o.index, len(layers))
        return [_add(f"{base}/{pos}", n)]
    if isinstance(o, UpdateLayer):
        k = _by_id(layers, o.id, "la capa")
        return _fields(f"{base}/{k}", layers[k], o.fields)
    if isinstance(o, DeleteLayer):
        return [_remove(f"{base}/{_by_id(layers, o.id, 'la capa')}")]
    idx = [_by_id(layers, x, "la capa") for x in dict.fromkeys(o.ids)]
    if isinstance(o, UpdateStyle):
        st = {k: v for k, v in o.style.model_dump().items() if v is not None}
        if not st:
            raise ValueError("update_style: «style» está vacío")
        return [op for k in idx for op in _fields(f"{base}/{k}", layers[k], st)]
    eje, lado, total = ("x", "w", board["width"]) if o.edge in ("left", "center", "right") else ("y", "h", board["height"])
    sel = [layers[k] for k in idx]
    a, b = (0, total) if len(sel) == 1 else (min(s[eje] for s in sel), max(s[eje] + s[lado] for s in sel))      # una sola: contra el lienzo
    out = []
    for k, s in zip(idx, sel, strict=True):
        v = a if o.edge in ("left", "top") else b - s[lado] if o.edge in ("right", "bottom") else (a + b - s[lado]) / 2
        out.append(_set(f"{base}/{k}/{eje}", int(v) if float(v).is_integer() else round(v, 2)))
    return out


def _whiteboard(c: dict, o) -> list[dict]:
    nodes, edges, groups = c["nodes"], c["edges"], c["groups"]
    if isinstance(o, AddNote):
        y = max((n["y"] + n["h"] for n in nodes), default=0) + 40
        n = {"kind": "note", "text": "", "x": 40, "y": y, "w": 180, "h": 80, **o.node}
        n.setdefault("id", _free_id(nodes, "n"))
        return [_add("/nodes/-", n)]
    if isinstance(o, UpdateNote):
        i = _by_id(nodes, o.id, "la nota")
        return _fields(f"/nodes/{i}", nodes[i], o.fields)
    if isinstance(o, DeleteNote):
        i = _by_id(nodes, o.id, "la nota")
        colgando = [k for k, e in enumerate(edges) if o.id in (e.get("from"), e.get("to"))]
        return [_remove(f"/edges/{k}") for k in reversed(colgando)] + [_remove(f"/nodes/{i}")]
    gid = _free_id(groups, "g")
    g = {"id": gid, "label": o.label, **({"color": o.color} if o.color else {})}
    return [_add("/groups/-", g)] + [_add(f"/nodes/{_by_id(nodes, x, 'la nota')}/group", gid) for x in dict.fromkeys(o.ids)]


def _data(c: dict, o) -> list[dict]:
    ws = c["widgets"]
    if isinstance(o, AddWidget):
        w = dict(o.widget)
        w.setdefault("id", _free_id(ws, "w"))
        w.setdefault("title", "")
        return [_add("/widgets/-", w)]
    i = _by_id(ws, o.id, "el gráfico")
    return _fields(f"/widgets/{i}", ws[i], o.fields) if isinstance(o, UpdateWidget) else [_remove(f"/widgets/{i}")]


def _page(c: dict, o) -> list[dict]:
    if isinstance(o, SetHtml):
        return [_set("/html", o.html)]
    n = c["html"].count(o.find)
    if n != 1:
        raise ValueError(f"replace_text: el texto buscado aparece {n} veces y debe aparecer una")
    return [_set("/html", c["html"].replace(o.find, o.replace))]


_CONVERT = {"docs": _docs, "slides": _slides, "sheet": _sheet, "design": _design, "whiteboard": _whiteboard, "data": _data, "page": _page}


def expand(kind: str, content: dict, ops) -> list[dict]:
    """Operaciones base equivalentes. Sin operaciones tipadas es exactamente `Kind.expand_ops` (mismo resultado que siempre)."""
    k = _kinds.get(kind)
    if not isinstance(ops, list) or not any(is_typed(kind, o) for o in ops):
        return k.expand_ops(content, ops)
    if len(ops) > _patch.MAX_OPS:
        raise _patch.PatchError(f"máximo {_patch.MAX_OPS} operaciones por parche")
    work, out = copy.deepcopy(content), []
    tramo: list[dict] = []

    def aplica(base: list[dict]) -> None:
        if base:
            base = copy.deepcopy(k.expand_ops(work, base))
            _patch.apply_into(work, base)
            out.extend(base)
    for o in ops:
        if is_typed(kind, o):
            aplica(tramo)
            tramo = []
            aplica(_CONVERT[kind](work, parse(kind, o)))
        else:
            tramo.append(o)
    aplica(tramo)
    if not out:
        raise _patch.PatchError("el parche no cambia nada")
    return out


def finite(value, path: str = "") -> None:
    """NaN e infinito no son JSON: un solo valor así dejaba el artefacto sin poder abrirse en la interfaz ni exportarse."""
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            raise ValueError(f"número no válido (NaN o infinito) en {path or '/'}")
    elif isinstance(value, dict):
        for k, v in value.items():
            finite(v, f"{path}/{k}")
    elif isinstance(value, list):
        for i, v in enumerate(value):
            finite(v, f"{path}/{i}")


def dry_run(kind: str, content: dict, ops) -> dict:
    """El contenido que quedaría. Lanza el mismo error que daría al aplicarlo; no guarda nada."""
    try:
        new = _patch.apply_ops(content, expand(kind, content, ops))
        finite(new)
        return _kinds.get(kind).validate(new)
    except (KeyError, TypeError, AttributeError, IndexError) as exc:
        raise ValueError(f"parche no válido para este tipo de artefacto ({type(exc).__name__}: {str(exc)[:120]})") from exc


# ── reparador determinista ────────────────────────────────────────────────────────────────────────────────────────
_FENCE = re.compile(r"^\s*```[A-Za-z0-9]*\s*\n?(.*?)\n?\s*```\s*$", re.S)
_ALIAS = {"replace": "set", "update": "set", "insert": "add", "append": "add", "delete": "remove", "del": "remove"}
_HEX3 = re.compile(r"^#[0-9a-fA-F]{3}$")
_COLOR_KEYS = {"color", "fill", "stroke", "background", "bg", "primary", "text"}


def _sin_comas_finales(s: str) -> str:
    """Quita la coma sobrante antes de «]» o «}», fuera de las cadenas."""
    return re.sub(r'("(?:[^"\\]|\\.)*")|,(\s*[\]}])', lambda m: m.group(1) or m.group(2), s)


def parse_text(raw: str):
    """JSON COMPLETO aunque venga entre ``` o con comas de más. ValueError si está truncado: no se completa nada."""
    m = _FENCE.match(raw)
    s = (m.group(1) if m else raw).strip()
    try:
        return json.loads(s)
    except json.JSONDecodeError:
        return json.loads(_sin_comas_finales(s))


def _forma(kind: str, ops):
    """1.ª pasada: la forma. Texto → JSON, objeto suelto → lista, alias de «op» y rutas escritas de otra manera."""
    if isinstance(ops, str):
        ops = parse_text(ops)
    if isinstance(ops, dict):
        ops = ops["ops"] if isinstance(ops.get("ops"), (list, dict)) and "op" not in ops else ops
        ops = [ops] if isinstance(ops, dict) else ops
    if not isinstance(ops, list):
        return ops
    propias = set(MODELS.get(kind, {}))
    out = []
    for o in ops:
        if isinstance(o, str):
            o = parse_text(o)
        if not isinstance(o, dict):
            out.append(o)
            continue
        o = dict(o)
        if "op" not in o:
            for clave in ("type", "action", "operation"):
                if isinstance(o.get(clave), str) and (o[clave] in propias or o[clave] in BASE_OPS or o[clave] in _ALIAS):
                    o["op"] = o.pop(clave)
                    break
            else:
                if len(o) == 1 and next(iter(o)) in propias and isinstance(next(iter(o.values())), dict):
                    nombre, cuerpo = next(iter(o.items()))
                    o = {"op": nombre, **cuerpo}
        if o.get("op") in _ALIAS and "path" in o:
            o["op"] = _ALIAS[o["op"]]
        p = o.get("path")
        if isinstance(p, str) and p and o.get("op") in BASE_OPS and not p.startswith("/"):
            con_barras = "/" in p                                      # «blocks/0/text» o «$.blocks[0].text»
            p = re.sub(r"\[(\d+|-)\]", r"/\1", p.removeprefix("$").lstrip("."))
            o["path"] = "/" + (p if con_barras else p.replace(".", "/")).strip("/")
        out.append(o)
    return out


def _valor(actual, v):
    """Ajusta el tipo de `v` al del valor que sustituye, solo cuando no hay duda."""
    if isinstance(v, str):
        s = v.strip()
        if isinstance(actual, (list, dict)) and s[:1] in "[{":
            try:
                nuevo = parse_text(s)
            except ValueError:
                return v
            return nuevo if isinstance(nuevo, type(actual)) else v
        if isinstance(actual, bool):
            return {"true": True, "false": False}.get(s.lower(), v)
        if isinstance(actual, (int, float)) and re.fullmatch(r"-?\d{1,15}(\.\d{1,10})?", s):
            return float(s) if "." in s else int(s)
    return v


def _colores(v, clave: str = ""):
    if isinstance(v, dict):
        return {k: _colores(x, k) for k, x in v.items()}
    if isinstance(v, list):
        return [_colores(x) for x in v]
    if isinstance(v, str) and clave in _COLOR_KEYS and _HEX3.match(v):
        return "#" + "".join(c * 2 for c in v[1:])
    return v


def _sentido(kind: str, content: dict, ops):
    """2.ª pasada: el significado. `set` de un campo que falta → `add`, tipos evidentes, colores cortos y campos obligatorios deducibles."""
    if not isinstance(ops, list):
        return ops
    k = _kinds.get(kind)
    work, out = copy.deepcopy(content), []
    for o in ops:
        if not isinstance(o, dict):
            out.append(o)
            continue
        o = _colores(o)
        modelo = MODELS.get(kind, {}).get(o.get("op"))
        if modelo is not None:
            for campo in ("index", "to", "before"):
                if campo in modelo.model_fields and isinstance(o.get(campo), str) and o[campo].strip().isdigit():
                    o[campo] = int(o[campo])
            for campo in ("block", "slide", "node", "widget", "fields", "style", "values", "ids"):
                if campo in modelo.model_fields and isinstance(o.get(campo), str):
                    o[campo] = _valor([] if campo in ("values", "ids") else {}, o[campo])
            if "ids" in modelo.model_fields and "ids" not in o and isinstance(o.get("id"), str):
                o["ids"] = [o.pop("id")]
            if isinstance(o.get("block"), dict):
                o["block"] = _bloque(o["block"])
            if isinstance(o.get("slide"), dict):
                o["slide"] = _diapositiva(o["slide"])
        elif o.get("op") in ("set", "add") and isinstance(o.get("path"), str) and "value" in o:
            partes = []
            try:
                partes = _patch.split_path(o["path"])
                padre = _patch._walk(work, partes[:-1])
            except (_patch.PatchError, IndexError):
                padre = None
            if partes and isinstance(padre, dict):
                if partes[-1] in padre:
                    o["value"] = _valor(padre[partes[-1]], o["value"])
                elif o["op"] == "set":
                    o["op"] = "add"
            elif partes and isinstance(padre, list):
                if partes[-1].isdigit() and int(partes[-1]) < len(padre):
                    o["value"] = _valor(padre[int(partes[-1])], o["value"])
                elif o["op"] == "set" and (partes[-1] == "-" or partes[-1] == str(len(padre))):
                    o = {**o, "op": "add", "path": "/" + "/".join([*partes[:-1], "-"])}
                if padre and isinstance(padre[0], dict):
                    o["value"] = _valor({}, o["value"])
            o["value"] = v = _colores(o["value"], partes[-1] if partes else "")
            if kind == "docs" and partes[:1] == ["blocks"]:
                o["value"] = [_bloque(x) for x in v] if len(partes) == 1 and isinstance(v, list) else _bloque(v) if len(partes) == 2 else v
            elif kind == "slides" and partes[:1] == ["slides"]:
                o["value"] = [_diapositiva(x) for x in v] if len(partes) == 1 and isinstance(v, list) else _diapositiva(v) if len(partes) == 2 else v
        out.append(o)
        try:
            _patch.apply_into(work, k.expand_ops(work, _CONVERT[kind](work, parse(kind, o)) if modelo is not None else [o]))
        except (ValueError, KeyError, TypeError, AttributeError, IndexError):
            pass                                                   # el ensayo completo dará el error exacto
    return out


def _bloque(b):
    if isinstance(b, dict) and "type" not in b:
        tipo = "list" if isinstance(b.get("items"), list) else "table" if isinstance(b.get("rows"), list) else "heading" if "level" in b else "paragraph" if isinstance(b.get("text"), str) else None
        return {"type": tipo, **b} if tipo else b
    return b


def _diapositiva(s):
    if isinstance(s, dict) and "layout" not in s:
        for clave, layout in (("bullets", "bullets"), ("left", "two_columns"), ("chart", "chart"), ("table", "table"), ("quote", "quote"), ("image", "image")):
            if clave in s:
                return {"layout": layout, **s}
        return {"layout": "title", **s}
    return s


def prepare(kind: str, content: dict, ops) -> tuple[list[dict], int]:
    """(operaciones que SÍ se pueden aplicar, nº de reparaciones). Error original si ni con dos pasadas vale."""
    try:
        dry_run(kind, content, ops)
        return ops, 0
    except (ValueError, RecursionError) as exc:
        original = exc
    cand = ops
    for n, pasada in enumerate((lambda x: _forma(kind, x), lambda x: _sentido(kind, content, x)), 1):
        try:
            cand = pasada(cand)
            dry_run(kind, content, cand)
            return cand, n
        except (ValueError, KeyError, TypeError, AttributeError, IndexError, RecursionError):
            continue
    raise original
