"""base.py — piezas comunes de la generación directa: qué se pide al modelo, qué se obtuvo y cómo se le devuelve un error concreto."""
from __future__ import annotations

import json
import re
import secrets
from dataclasses import dataclass, field


class Retry(ValueError):
    """La respuesta no sirve. El mensaje va al modelo en el siguiente intento, así que dice QUÉ corregir."""


class GenError(ValueError):
    """No se puede seguir. `code` lo traduce la interfaz."""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(detail or code)
        self.code = code


@dataclass
class Job:
    kind: str
    mode: str                                        # create | edit
    ask: str
    content: dict
    title: str = ""
    context: str = ""                                # archivos adjuntos (DATOS)
    history: list[str] = field(default_factory=list)  # peticiones anteriores de la persona
    selection: str = ""                              # qué tiene seleccionado, ya descrito
    limit: int = 24_000                              # caracteres de contexto que caben
    final: bool = False                              # último intento: se acepta lo aprovechable
    extra: dict = field(default_factory=dict)


@dataclass
class Prompt:
    text: str
    tokens: int
    schema: dict | None = None
    data: str = ""                                   # estado actual del artefacto (DATOS)


@dataclass
class Built:
    content: dict
    title: str = ""
    counts: dict = field(default_factory=dict)
    notes: list[dict] = field(default_factory=list)


def data_block(text: str) -> str:
    tag = secrets.token_hex(4)
    return f"«DATOS {tag}»\n{text}\n«FIN DATOS {tag}»"


def clip(text: str, n: int) -> str:
    return text if len(text) <= n else text[:max(0, n - 30)] + "\n[…recortado…]"


def one_line(v, n: int) -> str:
    """Texto de una línea con tope, sin partir la última palabra."""
    s = " ".join(str(v if v is not None else "").split())
    if len(s) <= n:
        return s
    corto = s[:n - 1]
    return (corto.rsplit(" ", 1)[0] if " " in corto[n // 2:] else corto).rstrip(" ,;:.") + "…"


def plain(v, n: int) -> str:
    """`one_line` sin marcas de Markdown (diapositivas, notas y lienzo muestran el texto tal cual)."""
    s = re.sub(r"\*\*(.+?)\*\*", r"\1", str(v if v is not None else ""))
    s = re.sub(r"^\s*(?:[-*•]\s+|#{1,6}\s+)", "", s)
    return one_line(s.replace("`", ""), n)


def parse_json(text: str) -> dict:
    """El objeto JSON de la respuesta aunque venga entre ``` o con texto alrededor. Un JSON cortado no se completa: se pide otra vez."""
    from app.artifacts.contract import parse_text
    t = (text or "").strip()
    a, b = t.find("{"), t.rfind("}")
    for cand in (t, t[a:b + 1] if 0 <= a < b else ""):
        if not cand:
            continue
        try:
            v = parse_text(cand)
        except (json.JSONDecodeError, RecursionError):
            continue
        if isinstance(v, dict):
            return v
    raise Retry("La respuesta no era un objeto JSON completo. Devuelve solo el objeto JSON pedido, más breve si hace falta.")


def items(d: dict, key: str) -> list[dict]:
    v = d.get(key)
    return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []


def integer(v) -> int | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, float) and v.is_integer():
        return int(v)
    m = re.fullmatch(r"\s*\[?(\d{1,5})\]?\s*", v) if isinstance(v, str) else None
    return int(m.group(1)) if m else None


def S(**kw) -> dict:                                 # noqa: N802 — «S» de schema
    return {"type": "string", **kw}


def obj(props: dict, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": props, "required": list(props) if required is None else required}


def arr(item: dict, lo: int = 0, hi: int | None = None) -> dict:
    return {"type": "array", "items": item, **({"minItems": lo} if lo else {}), **({"maxItems": hi} if hi else {})}
