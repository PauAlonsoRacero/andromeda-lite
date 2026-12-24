"""core/webgen/spec.py — WebSpec (JSON Schema) del maestro P28."""
from __future__ import annotations

HEX = {"type": "string", "pattern": r"^#[0-9a-fA-F]{6}$"}
COMPONENTES = ["header", "hero", "grid", "cards", "form", "footer", "text"]
WEB_SPEC = {"type": "object", "additionalProperties": False,
            "required": ["brief", "audiencia", "tokens", "layout", "paginas", "accesibilidad"], "properties": {
    "brief": {"type": "string", "maxLength": 2000}, "audiencia": {"type": "string", "maxLength": 300},
    "tokens": {"type": "object", "additionalProperties": False, "required": ["paleta", "tipografia"], "properties": {
        "paleta": {"type": "array", "minItems": 4, "maxItems": 6, "items": {"type": "object", "additionalProperties": False,
                   "required": ["nombre", "hex"], "properties": {"nombre": {"type": "string", "maxLength": 30}, "hex": HEX}}},
        "tipografia": {"type": "object", "additionalProperties": False, "properties": {
            "titulos": {"type": "string", "maxLength": 80}, "cuerpo": {"type": "string", "maxLength": 80},
            "escala": {"type": "number", "minimum": 1.05, "maximum": 1.6}}},
        "espaciado": {"type": "number", "minimum": 0.5, "maximum": 2.5}}},
    "layout": {"type": "object", "additionalProperties": False, "properties": {
        "concepto": {"type": "string", "maxLength": 500}, "wireframe_ascii": {"type": "string", "maxLength": 3000},
        "alineacion": {"enum": ["izquierda", "centro"]}}},
    "paginas": {"type": "array", "minItems": 1, "maxItems": 5, "items": {"type": "object", "additionalProperties": False,
                "required": ["ruta", "secciones"], "properties": {
                    "ruta": {"type": "string", "pattern": r"^(index|[a-z0-9-]{1,40})\.html$"},
                    "titulo": {"type": "string", "maxLength": 120},
                    "secciones": {"type": "array", "minItems": 1, "maxItems": 20, "items": {"type": "object", "additionalProperties": False,
                                  "required": ["componente", "contenido"], "properties": {
                                      "componente": {"enum": COMPONENTES}, "contenido": {"type": "object"}}}}}}},
    "interacciones": {"type": "array", "maxItems": 10, "items": {"type": "string", "maxLength": 200}},
    "accesibilidad": {"type": "object", "additionalProperties": False, "required": ["lang"], "properties": {
        "lang": {"type": "string", "pattern": r"^[a-z]{2}(-[A-Z]{2})?$"}, "alt_textos": {"type": "object"}}}}}
REVIEW_SCHEMA = {"type": "object", "required": ["genericos", "cambios"], "properties": {
    "genericos": {"type": "array", "maxItems": 10, "items": {"type": "string", "maxLength": 300}},
    "cambios": {"type": "array", "maxItems": 10, "items": {"type": "object", "properties": {
        "ruta": {"type": "string"}, "valor": {}}, "required": ["ruta", "valor"]}}}}
