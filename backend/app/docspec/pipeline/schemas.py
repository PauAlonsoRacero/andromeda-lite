"""core/docgen/schemas.py — DocSpec, SheetSpec, SlideSpec (WebSpec vive en core/webgen) y un validador de JSON Schema
reducido (type, properties, required, additionalProperties:false, items, min/maxItems, maxLength, enum, pattern,
minimum/maximum, oneOf de tipos de bloque). Sin dependencias nuevas: `jsonschema` no está en los requisitos."""
from __future__ import annotations

import re

_TXT = {"type": "string", "maxLength": 4000}
INLINE = {"type": "string", "maxLength": 2000}
HEX = {"type": "string", "pattern": r"^#[0-9a-fA-F]{6}$"}
CHART = {"type": "object", "additionalProperties": False, "properties": {
    "kind": {"enum": ["bar", "line", "pie", "waterfall"]}, "categories": {"type": "array", "maxItems": 20, "items": INLINE},
    "series": {"type": "array", "maxItems": 5, "items": {"type": "object", "additionalProperties": False,
               "required": ["name", "values"], "properties": {"name": INLINE,
               "values": {"type": "array", "maxItems": 20, "items": {"type": "number"}}}}}}}
# Tema de documento o presentación. `system` es uno de los temas de config/design_systems; con él mandan los motores de `environments`.
THEME = {"primary": HEX, "background": HEX, "text": HEX, "accent": HEX, "surface": HEX, "muted": HEX,
         "system": {"type": "string", "pattern": r"^[a-z][a-z_]{1,39}$"},
         "font_heading": {"enum": ["system", "Georgia", "Helvetica", "Palatino", "Verdana", "Menlo"]},
         "font_body": {"enum": ["system", "Georgia", "Helvetica", "Palatino", "Verdana", "Menlo"]}}
BLOCK = {"type": "object", "additionalProperties": False, "required": ["type"], "properties": {
    "type": {"enum": ["heading", "paragraph", "list", "table", "image", "page_break", "code", "toc", "footnote", "callout", "chart"]},
    "tone": {"enum": ["info", "positive", "warning", "negative"]}, "chart": CHART,
    "source": {"type": "string", "pattern": r"^b[a-z0-9]{5,15}$"},
    "level": {"type": "integer", "minimum": 1, "maximum": 3},
    "text": _TXT, "ordered": {"type": "boolean"},
    "items": {"type": "array", "maxItems": 200, "items": {"type": ["string", "object"]}},
    "header": {"type": "array", "maxItems": 30, "items": INLINE},
    "rows": {"type": "array", "maxItems": 2000, "items": {"type": "array", "maxItems": 30, "items": {"type": ["string", "number", "null"]}}},
    "path": {"type": "string", "maxLength": 400}, "alt": {"type": "string", "maxLength": 300}, "language": {"type": "string", "maxLength": 20},
    "id": {"type": "string", "pattern": r"^b[a-z0-9]{5,15}$"}}}      # ART2-006: id estable por bloque (opcional; los exportadores lo ignoran)
DOC_FONTS = ["system", "Georgia", "Helvetica", "Palatino", "Verdana", "Menlo"]
DOC_SPEC = {"type": "object", "additionalProperties": False, "required": ["title", "blocks"], "properties": {
    "title": {"type": "string", "maxLength": 300}, "lang": {"type": "string", "pattern": r"^[a-z]{2}(-[A-Z]{2})?$"},
    "font_body": {"type": "string", "enum": DOC_FONTS},
    "font_headings": {"type": "string", "enum": DOC_FONTS},
    "page_numbers": {"type": "boolean"}, "show_title": {"type": "boolean"}, "cover": {"type": "boolean"},
    "theme": {"type": "object", "additionalProperties": False, "properties": THEME},          # ART2-016: tema del documento
    "blocks": {"type": "array", "minItems": 1, "maxItems": 2000, "items": BLOCK}}}
CELL = {"type": ["string", "number", "boolean", "null", "object"]}
SHEET_SPEC = {"type": "object", "additionalProperties": False, "required": ["sheets"], "properties": {
    "sheets": {"type": "array", "minItems": 1, "maxItems": 20, "items": {"type": "object", "additionalProperties": False,
               "required": ["name", "rows"], "properties": {
                   "name": {"type": "string", "maxLength": 31, "pattern": r"^[^\[\]:*?/\\]+$"},
                   "header": {"type": "array", "maxItems": 50, "items": INLINE},
                   "rows": {"type": "array", "maxItems": 10000, "items": {"type": "array", "maxItems": 50, "items": CELL}},
                   "formats": {"type": "object"}, "freeze_header": {"type": "boolean"},
                   "chart": {"type": "object", "additionalProperties": False, "properties": {
                       "kind": {"enum": ["bar", "line"]}, "title": INLINE, "x_col": {"type": "integer", "minimum": 1},
                       "y_cols": {"type": "array", "items": {"type": "integer", "minimum": 1}, "maxItems": 6}}}}}}}}
# Aspecto que la persona da a un campo con la barra de diseño. El color puede ser un papel del tema («primary»): así sigue al cambiar de estilo.
_TONO = {"type": "string", "pattern": r"^(#[0-9a-fA-F]{6}|[a-z][a-z0-9-]{1,19})$"}
LOOK = {"type": "object", "additionalProperties": False, "properties": {
    "color": _TONO, "scale": {"type": "number", "minimum": 0.5, "maximum": 2}, "bold": {"type": "boolean"}, "align": {"enum": ["left", "center", "right"]},
    "font": {"enum": ["heading", "body", "mono"]}, "space": {"type": "number", "minimum": 0.4, "maximum": 2.5}}}
LOOK_FIELDS = ("title", "subtitle", "bullets", "left_title", "left", "right_title", "right", "quote", "author", "kpis", "steps", "cards")
SLIDE_SPEC = {"type": "object", "additionalProperties": False, "required": ["title", "slides"], "properties": {
    "title": {"type": "string", "maxLength": 200}, "theme": {"type": "object", "additionalProperties": False, "properties": {
        **THEME, "master": {"enum": ["plain", "claro", "oscuro", "sobrio"]}}},      # ART2-014: patrón maestro del tema
    "lang": {"type": "string", "pattern": r"^[a-z]{2}$"}, "mode": {"enum": ["visual", "technical"]},
    "slides": {"type": "array", "minItems": 1, "maxItems": 60, "items": {"type": "object", "additionalProperties": False,
               "required": ["layout", "title"], "properties": {
                   "layout": {"enum": ["title", "bullets", "two_columns", "chart", "quote", "section", "image", "table", "kpi", "timeline", "cards", "agenda"]},
                   "id": {"type": "string", "pattern": r"^[a-z][a-z0-9_-]{0,23}$"},
                   "image": {"type": "string", "maxLength": 3_000_000, "pattern": r"^data:image/(png|jpeg|gif|webp);base64,[A-Za-z0-9+/=]+$"},
                   "image_ref": {"type": "object", "additionalProperties": False, "required": ["asset", "sha256"], "properties": {      # ART2-014: activo + hash
                       "asset": {"type": "string", "pattern": r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$"}, "sha256": {"type": "string", "pattern": r"^[0-9a-f]{64}$"}}},
                   "title": {"type": "string", "maxLength": 120}, "subtitle": {"type": "string", "maxLength": 200},
                   "bullets": {"type": "array", "maxItems": 8, "items": {"type": "string", "maxLength": 160}},
                   "left_title": {"type": "string", "maxLength": 60}, "right_title": {"type": "string", "maxLength": 60},
                   "left": {"type": "array", "maxItems": 6, "items": {"type": "string", "maxLength": 140}},
                   "right": {"type": "array", "maxItems": 6, "items": {"type": "string", "maxLength": 140}},
                   "chart": CHART,
                   "kpis": {"type": "array", "maxItems": 3, "items": {"type": "object", "additionalProperties": False, "required": ["value", "label"], "properties": {
                       "value": {"type": "string", "maxLength": 24}, "label": {"type": "string", "maxLength": 80}, "delta": {"type": "string", "maxLength": 40}}}},
                   "cards": {"type": "array", "maxItems": 6, "items": {"type": "object", "additionalProperties": False, "required": ["title"], "properties": {
                       "title": {"type": "string", "maxLength": 60}, "text": {"type": "string", "maxLength": 160}, "icon": {"type": "string", "maxLength": 20}}}},
                   "steps": {"type": "array", "maxItems": 6, "items": {"type": "object", "additionalProperties": False, "required": ["title"], "properties": {
                       "when": {"type": "string", "maxLength": 30}, "title": {"type": "string", "maxLength": 80}, "text": {"type": "string", "maxLength": 160}}}},
                   "author": {"type": "string", "maxLength": 80}, "source": {"type": "string", "maxLength": 200},
                   "table": {"type": "object", "additionalProperties": False, "properties": {
                       "header": {"type": "array", "maxItems": 8, "items": {"type": "string", "maxLength": 80}},
                       "rows": {"type": "array", "maxItems": 12, "items": {"type": "array", "maxItems": 8, "items": {"type": "string", "maxLength": 80}}}}},
                   "look": {"type": "object", "additionalProperties": False, "properties": {**{k: LOOK for k in LOOK_FIELDS},
                       "slide": {"type": "object", "additionalProperties": False, "properties": {"background": _TONO}}}},
                   "quote": {"type": "string", "maxLength": 300}, "notes": {"type": "string", "maxLength": 2000}}}}}}

_TIPOS = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "object": dict, "array": list, "null": type(None)}


def validate(value, schema: dict, path: str = "$") -> list[str]:
    """Errores exactos con la ruta JSON (para devolvérselos al modelo en el reintento)."""
    errs: list[str] = []
    t = schema.get("type")
    if t is not None:
        tipos = t if isinstance(t, list) else [t]
        ok = any(isinstance(value, _TIPOS[x]) and not (x in ("integer", "number") and isinstance(value, bool)) for x in tipos)
        if not ok:
            return [f"{path}: se esperaba {t}"]
    if "enum" in schema and value not in schema["enum"]:
        errs.append(f"{path}: debe ser uno de {schema['enum']}")
    if isinstance(value, str):
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            errs.append(f"{path}: máximo {schema['maxLength']} caracteres")
        if "pattern" in schema and not re.search(schema["pattern"], value):
            errs.append(f"{path}: no cumple el patrón {schema['pattern']}")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            errs.append(f"{path}: mínimo {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            errs.append(f"{path}: máximo {schema['maximum']}")
    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            errs.append(f"{path}: al menos {schema['minItems']} elementos")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            errs.append(f"{path}: como mucho {schema['maxItems']} elementos")
        if "items" in schema:
            for i, v in enumerate(value[:5000]):
                errs += validate(v, schema["items"], f"{path}[{i}]")
    if isinstance(value, dict):
        for k in schema.get("required", []):
            if k not in value:
                errs.append(f"{path}: falta «{k}»")
        props = schema.get("properties", {})
        if schema.get("additionalProperties") is False:
            for k in value:
                if k not in props:
                    errs.append(f"{path}: campo no permitido «{k}»")
        for k, sub in props.items():
            if k in value:
                errs += validate(value[k], sub, f"{path}.{k}")
    return errs[:50]
