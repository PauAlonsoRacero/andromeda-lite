"""tool_schema.py — piezas para describir los parámetros de una herramienta."""
from __future__ import annotations


def _compact_params(p: dict) -> dict:
    """Mismo esquema sin las descripciones de parámetros (nombres, tipos, enums y obligatorios se conservan)."""
    props = {}
    for k, v in p.get("properties", {}).items():
        props[k] = {kk: (_compact_params(vv) if kk == "items" and isinstance(vv, dict) and vv.get("type") == "object" else vv)
                    for kk, vv in v.items() if kk != "description"}
    return {"type": "object", "properties": props, "required": p.get("required", [])}


def _obj(props: dict, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": props, "required": required or []}


def _str(desc: str) -> dict:
    return {"type": "string", "description": desc}
