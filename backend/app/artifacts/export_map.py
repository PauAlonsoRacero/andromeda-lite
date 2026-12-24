"""export_map.py — ART2-003: mapa bloque × formato y huella de contenido de un artefacto.

Una exportación no es buena por «reabrirse» (G-06): cada elemento del contenido se REPRESENTA en el formato o se DECLARA omitido/degradado.
`BLOCK_FORMAT_MAP` es la tabla de referencia (la usan las pruebas y el documento de cierre); `expected()` calcula, para un contenido y un formato,
los textos que tienen que aparecer en el archivo y la lista de pérdidas declaradas; `fingerprint()` es la huella que viaja en el manifiesto.
Todo es puro (sin disco ni red) y no confía en el contenido: solo lee.
"""
from __future__ import annotations

import hashlib
import json
import re

OK, DEGRADED, OMITTED = "ok", "degradado", "omitido"

# tipo de artefacto → elemento → formato → estado
BLOCK_FORMAT_MAP: dict[str, dict[str, dict[str, str]]] = {
    "docs": {
        "heading": {"md": OK, "html": OK, "docx": OK, "pdf": OK},
        "paragraph": {"md": OK, "html": OK, "docx": OK, "pdf": OK},
        "code": {"md": OK, "html": DEGRADED, "docx": DEGRADED, "pdf": DEGRADED},        # sin lenguaje en html/docx/pdf
        "list": {"md": OK, "html": DEGRADED, "docx": OK, "pdf": OK},               # md/html aplanan los niveles
        "table": {"md": OK, "html": OK, "docx": OK, "pdf": OK},
        "image": {"md": OK, "html": OK, "docx": OK, "pdf": OK},                          # si el activo falta: se declara
        "callout": {"md": OK, "html": OK, "docx": OK, "pdf": OK},
        "chart": {"md": DEGRADED, "html": OK, "docx": OK, "pdf": OK},                    # md: la tabla de sus datos
        "page_break": {"md": DEGRADED, "html": DEGRADED, "docx": OK, "pdf": OK},         # «---» / <hr>
    },
    "slides": {
        "title": {"pptx": OK, "pdf": OK, "html": OK},
        "bullets": {"pptx": OK, "pdf": OK, "html": OK},
        "two_columns": {"pptx": OK, "pdf": OK, "html": OK},
        "quote": {"pptx": OK, "pdf": OK, "html": OK},
        "table": {"pptx": OK, "pdf": OK, "html": OK},
        "chart": {"pptx": OK, "pdf": OK, "html": DEGRADED},                              # html: tabla de datos
        "image": {"pptx": OK, "pdf": OK, "html": OK},
        "kpi": {"pptx": OK, "pdf": OK, "html": OK},
        "timeline": {"pptx": OK, "pdf": OK, "html": OK},
        "cards": {"pptx": OK, "pdf": OK, "html": OK},
        "agenda": {"pptx": OK, "pdf": OK, "html": OK},
        "notes": {"pptx": OK, "pdf": OMITTED, "html": OK},
    },
    "whiteboard": {
        "note": {"svg": OK, "png": OK}, "shape": {"svg": OK, "png": OK}, "text": {"svg": OK, "png": OK},
        "group": {"svg": OK, "png": OK}, "edge": {"svg": OK, "png": OK}, "edge_label": {"svg": OK, "png": OK},
    },
    "design": {
        "artboard_layers": {"png": DEGRADED, "pdf": OK, "svg": DEGRADED, "zip": OK},     # png/svg: solo el primero
        "artboard_svg": {"png": OMITTED, "pdf": OMITTED, "svg": DEGRADED, "zip": OK},
        "artboard_html": {"png": OMITTED, "pdf": OMITTED, "svg": OMITTED, "html": OK, "zip": DEGRADED},   # zip: .html sin rasterizar
    },
    "sheet": {"cell": {"xlsx": OK, "csv": OK}, "formula": {"xlsx": OK, "csv": DEGRADED}},  # csv lleva el valor, no la fórmula
}


def state(kind: str, element: str, fmt: str) -> str:
    return BLOCK_FORMAT_MAP.get(kind, {}).get(element, {}).get(fmt, OMITTED)


# Campos que cada layout MUESTRA (en el visor, PPTX y PDF). Lo demás son restos de un cambio de diseño: no se exportan y se declaran.
LAYOUT_FIELDS = {"title": ("subtitle",), "section": ("subtitle",), "bullets": ("bullets",), "two_columns": ("left_title", "left", "right_title", "right"), "quote": ("quote",),
                 "table": ("table",), "chart": ("chart",), "image": ("image", "image_ref"), "kpi": ("kpis",), "timeline": ("steps",), "cards": ("cards",), "agenda": ("bullets",)}
_SLIDE_FIELDS = ("subtitle", "bullets", "left_title", "left", "right_title", "right", "quote", "table", "chart", "image", "image_ref", "kpis", "steps", "cards", "author", "source")
# Con tema (`slide_view.themed`) el gráfico lleva su lectura al lado, la cita su autor y todas pueden llevar fuente.
THEMED_EXTRA = {"chart": ("bullets",), "quote": ("author",), "image": ("bullets",)}


def visible(s: dict, themed: bool = False) -> tuple[str, ...]:
    lay = s.get("layout")
    return LAYOUT_FIELDS.get(lay, ()) + ((*THEMED_EXTRA.get(lay, ()), "source") if themed else ())


def slide_texts(s: dict, themed: bool = False) -> list[str]:
    """Textos que una diapositiva MUESTRA según su layout."""
    vis = visible(s, themed)
    out = [str(s.get("title", ""))]
    if themed and s.get("layout") == "quote" and out[0] == "·":           # título de relleno: no se dibuja
        out = []
    out += [str(s.get(k, "")) for k in ("author", "source") if k in vis]
    out += [str(k.get(c, "")) for k in (s.get("kpis") or [] if "kpis" in vis else []) for c in ("value", "label", "delta")]
    out += [str(p.get(c, "")) for p in (s.get("steps") or [] if "steps" in vis else []) for c in ("when", "title", "text")]
    out += [str(q.get(c, "")) for q in (s.get("cards") or [] if "cards" in vis else []) for c in ("title", "text")]
    out += [str(s.get(k, "")) for k in ("left_title", "right_title") if k in vis]
    if "subtitle" in vis:
        out.append(str(s.get("subtitle", "")))
    if "quote" in vis:
        out.append(str(s.get("quote", "")))
    out += [str(x) for k in ("bullets", "left", "right") if k in vis for x in (s.get(k) or [])]
    if "table" in vis:
        tb = s.get("table") or {}
        out += _cells(tb.get("header") or []) + [c for r in tb.get("rows") or [] for c in _cells(r)]
    if "chart" in vis:
        ch = s.get("chart") or {}
        out += [str(c) for c in ch.get("categories") or []] + [str(x.get("name", "")) for x in ch.get("series") or []]
    return [t for t in out if norm(t)]


def _themed(content: dict) -> bool:
    from app.artifacts.slide_view import themed
    return themed(content)


def hidden_fields(content: dict) -> list[str]:
    """Avisos de campos con contenido que el layout de su diapositiva no muestra."""
    out, con = [], _themed(content)
    for i, s in enumerate(content.get("slides", []), 1):
        vis = visible(s, con)
        extra = [k for k in _SLIDE_FIELDS if s.get(k) and k not in vis and not (k == "image_ref" and "image" in vis)]
        if extra:
            out.append(f"diapositiva {i}: campos que su diseño no muestra y no se exportan ({', '.join(extra)})")
    return out


# ── normalización común (contenido de origen y texto extraído del archivo) ──────────────────────────────────────────────────────
_LINK = re.compile(r"\[([^\]]{1,500})\]\(([^)\s]{1,2000})\)")


def norm(t: str) -> str:
    """Forma comparable: sin enlaces markdown (queda el texto), sin marcas de énfasis ni escapes, sin espacios."""
    t = _LINK.sub(r"\1", str(t))
    return re.sub(r"[\s*`\\_]+", "", t)


def _item_text(it) -> str:
    from app.docspec.pipeline.render import item_text
    return it if isinstance(it, str) else item_text(it)


def _cells(values) -> list[str]:
    return ["" if v is None else str(v) for v in values]


def source_texts(kind: str, content: dict) -> list[str]:
    """Todos los textos del contenido, sin filtrar por formato (la huella)."""
    out: list[str] = []
    if kind == "docs":
        for b in content.get("blocks", []):
            t = b.get("type")
            if t in ("heading", "paragraph", "code", "callout"):
                out.append(str(b.get("text", "")))
            elif t == "chart":
                ch = b.get("chart") or {}
                out += [str(b.get("text", "")), *(str(c) for c in ch.get("categories") or []), *(str(x.get("name", "")) for x in ch.get("series") or [])]
            elif t == "list":
                out += [_item_text(i) for i in b.get("items", [])]
            elif t == "table":
                out += _cells(b.get("header") or []) + [c for r in b.get("rows", []) for c in _cells(r)]
    elif kind == "slides":
        for s in content.get("slides", []):
            out += slide_texts(s, _themed(content))
    elif kind == "whiteboard":
        out += [str(n.get("text", "")) for n in content.get("nodes", [])]
        out += [str(e.get("label", "")) for e in content.get("edges", [])]
        used = {n.get("group") for n in content.get("nodes", [])}
        out += [str(g.get("label") or g.get("name") or "") for g in content.get("groups", []) if isinstance(g, dict) and g.get("id") in used]
    elif kind == "design":
        for b in content.get("artboards", []):
            for ly in b.get("layers") or []:
                if ly.get("type") == "text":
                    out.append(str(ly.get("text", "")))
    elif kind == "sheet":
        out += sheet_strings(content)
    return [t for t in out if norm(t)]


# ── hojas: v1 ({columns, rows}) y v2 ({sheets, active}) ──────────────────────────────────────────────────────────────────────────
def _sheet_list(content: dict, only_active: bool = False) -> list[dict]:
    if isinstance(content, dict) and "sheets" in content:
        sh = [s for s in content["sheets"] if isinstance(s, dict)]
        a = content.get("active", 0)
        return [sh[a]] if only_active and isinstance(a, int) and 0 <= a < len(sh) else sh
    return [{"rows": (content or {}).get("rows", [])}]


def _is_formula(v) -> bool:
    return isinstance(v, str) and v.startswith("=")


def sheet_strings(content: dict, only_active: bool = False) -> list[str]:
    """Textos literales de las celdas (no fórmulas: su resultado depende del motor). `'=x` es el texto «=x» (el apóstrofo es el escape)."""
    out = []
    for sh in _sheet_list(content, only_active):
        for r in sh.get("rows", []):
            for v in r:
                if isinstance(v, str) and v != "" and not _is_formula(v):
                    out.append(v[1:] if v[:1] == "'" and v[1:2] in ("=", "+", "-", "@") else v)
    return out


def sheet_cells(content: dict, fmt: str) -> int:
    """Celdas con valor que el archivo debe llevar. XLSX: todas las pestañas, fórmulas incluidas. CSV: solo la pestaña activa y sin las fórmulas
    (llevan su valor calculado, que puede salir vacío)."""
    n = 0
    for sh in _sheet_list(content, only_active=(fmt == "csv")):
        for r in sh.get("rows", []):
            for v in r:
                if v in (None, "") or (fmt == "csv" and _is_formula(v)):
                    continue
                n += 1
    return n


def counts(kind: str, content: dict) -> dict:
    """Recuentos estructurales: lo que debe sobrevivir aunque el texto se reformatee."""
    if kind == "docs":
        bl = content.get("blocks", [])
        return {"blocks": len(bl), "tables": sum(b.get("type") == "table" for b in bl), "images": sum(b.get("type") == "image" for b in bl),
                "cells": sum(len(b.get("header") or []) + sum(len(r) for r in b.get("rows", [])) for b in bl if b.get("type") == "table")}
    if kind == "slides":
        sl = content.get("slides", [])
        return {"slides": len(sl), "tables": sum(s.get("layout") == "table" for s in sl), "charts": sum(s.get("layout") == "chart" for s in sl),
                "images": sum(s.get("layout") == "image" for s in sl), "notes": sum(bool(s.get("notes")) for s in sl)}
    if kind == "whiteboard":
        return {"nodes": len(content.get("nodes", [])), "edges": len(content.get("edges", [])), "groups": len(content.get("groups", []))}
    if kind == "design":
        ab = content.get("artboards", [])
        return {"artboards": len(ab), "html": sum(b.get("kind") == "html" for b in ab), "layers": sum(len(b.get("layers") or []) for b in ab)}
    if kind == "sheet":
        return {"cells": sum(1 for r in content.get("rows", []) for v in r if v not in (None, ""))}
    return {}


def fingerprint(kind: str, content: dict) -> dict:
    """Huella de contenido: recuentos + sha-256 de los textos normalizados, en orden. Estable entre exportaciones del mismo contenido."""
    texts = [norm(t) for t in source_texts(kind, content)]
    h = hashlib.sha256(json.dumps(texts, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()
    return {"kind": kind, "texts": len(texts), "text_sha256": h, **counts(kind, content)}


# ── qué debe aparecer en un formato y qué se declara perdido ────────────────────────────────────────────────────────────────────
def expected(kind: str, content: dict, fmt: str) -> tuple[list[str], list[str]]:
    """(textos que DEBEN estar en el archivo, pérdidas declaradas). Lo que un formato no puede llevar se saca de los esperados Y se declara."""
    texts = source_texts(kind, content)
    declared: list[str] = []
    if kind == "docs":
        bl = content.get("blocks", [])
        if fmt == "md":                                                    # `![alt](…)` lleva el alt siempre
            texts = texts + [str(b["alt"]) for b in bl if b.get("type") == "image" and b.get("alt")]
        if fmt == "html" and any(isinstance(i, dict) and int(i.get("level", 0) or 0) > 0 for b in bl if b.get("type") == "list" for i in b.get("items", [])):
            declared.append("niveles de lista aplanados (el HTML no los lleva)")
        if fmt in ("md", "html") and any(b.get("type") == "page_break" for b in bl):
            declared.append("salto de página sustituido por un separador")
        if fmt == "md" and any(b.get("type") == "chart" for b in bl):
            declared.append("gráficos exportados como tabla de datos")
        if fmt in ("html", "docx", "pdf") and any(b.get("type") == "code" and b.get("language") for b in bl):
            declared.append("lenguaje de los bloques de código no representado")
    elif kind == "slides":
        sl = content.get("slides", [])
        declared += hidden_fields(content)
        if fmt == "pdf" and any(s.get("notes") for s in sl):
            declared.append("notas del orador no incluidas en el PDF")
        if fmt == "pptx":                                                  # gráficos: sus textos viven en el objeto gráfico, se comprueban aparte
            pass                                                           # los textos del gráfico se extraen del objeto gráfico (extract_text)
    elif kind == "design":
        ab = content.get("artboards", [])
        if fmt in ("png", "pdf"):
            skipped = [b["id"] for b in ab if "layers" not in b]
            if skipped:
                declared.append(f"artboards sin capas omitidos en {fmt.upper()}: {', '.join(skipped)} (sin renderizador seguro; están en el zip)")
        if fmt in ("png", "svg") and len(ab) > 1:
            declared.append(f"solo se exportó el primer artboard; hay {len(ab) - 1} más (usa el zip para todos)")
        texts = []                                                           # el texto va dentro de capas/SVG: se comprueba en el propio exportador
    elif kind == "sheet":
        if fmt == "csv":
            texts = sheet_strings(content, only_active=True)
            if any(_is_formula(v) for sh in _sheet_list(content, True) for r in sh.get("rows", []) for v in r):
                declared.append("fórmulas exportadas como su valor calculado")
            if len(_sheet_list(content)) > 1:
                declared.append("solo se exportó la pestaña activa del libro (usa XLSX para todas)")
    return texts, declared
