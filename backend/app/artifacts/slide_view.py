"""slide_view.py — puente entre una presentación guardada y los motores de `environments`: quién la dibuja y con qué estilo.

Una presentación con tema (`theme.system`), o que use los diseños nuevos (cifras, cronología) o el modo técnico, la dibuja `slides_engine`; las
de siempre siguen por su camino y salen igual que antes."""
from __future__ import annotations

import base64
from pathlib import Path

from app.artifacts import assemble
from app.docspec.pipeline import render
from app.environments import design_system as D
from app.environments import scene, slides_engine


def themed(content: dict) -> bool:
    return bool((content.get("theme") or {}).get("system")) or content.get("mode") == "technical" or any(s.get("look") or s.get("layout") in ("kpi", "timeline", "cards", "agenda") for s in content.get("slides", []))


def style(content: dict) -> D.Style:
    th = content.get("theme") or {}
    return D.from_content(th) or D.resolve("swiss_minimal", tokens={k: v for k, v in th.items() if k in D.COLORS})


def items(content: dict, assets_dir: Path | None = None) -> list[dict]:
    """Diapositivas como las esperan los motores. Una imagen que no se puede leer queda como hueco: `missing` dice cuáles."""
    out, separador = [], 0
    for s in content["slides"]:
        src = None
        if s["layout"] == "image" and (s.get("image") or s.get("image_ref")):
            raw = render.slide_image_bytes(s, assets_dir)
            if raw is None:
                raise ValueError(f"la imagen de la diapositiva {len(out) + 1} no se pudo leer (activo ausente o con hash distinto)")
            src = f"data:{_mime(raw)};base64," + base64.b64encode(raw).decode()
        separador += s["layout"] == "section"
        out.append({"section": assemble.section_of(s, src, separador), "notes": s.get("notes", "")})
    return out


def _mime(raw: bytes) -> str:
    return "image/png" if raw[:4] == b"\x89PNG" else "image/gif" if raw[:3] == b"GIF" else "image/webp" if raw[8:12] == b"WEBP" else "image/jpeg"


def footer(content: dict) -> str:
    return str(content.get("title") or "")[:60]


def scenes(content: dict, assets_dir: Path | None = None) -> list[scene.Scene]:
    return slides_engine.compose_all(items(content, assets_dir), style(content), lang=str(content.get("lang") or "es"), footer=footer(content))


def fields(e: scene.Scene) -> list[dict]:
    """Zonas editables de una diapositiva ya dibujada: qué campo es, dónde está (en tantos por ciento) y con qué letra se escribe."""
    out: dict[str, dict] = {}
    w, h = e.board["width"], e.board["height"]
    for ly in e.board["layers"]:
        f = scene.field_of(ly.get("name", ""))
        if not f:
            continue
        x0, y0, x1, y1 = min(ly["x"], ly["x"] + ly["w"]), min(ly["y"], ly["y"] + ly["h"]), max(ly["x"], ly["x"] + ly["w"]), max(ly["y"], ly["y"] + ly["h"])
        b = out.setdefault(f, {"field": f, "box": [x0, y0, x1, y1], "size": 0, "align": "left", "font": "sans", "bold": False, "color": "", "background": e.board["background"]})
        b["box"] = [min(b["box"][0], x0), min(b["box"][1], y0), max(b["box"][2], x1), max(b["box"][3], y1)]
        if ly["type"] == "text" and not b["size"]:
            b |= {"size": round(ly["fontSize"] / w * 100, 3), "align": ly.get("align", "left"), "font": ly.get("font", "sans"), "bold": ly.get("fontWeight") == "bold", "color": ly["color"]}
    for b in out.values():
        x0, y0, x1, y1 = b["box"]
        b["box"] = [round(100 * x0 / w, 2), round(100 * y0 / h, 2), round(100 * (x1 - x0) / w, 2), round(100 * (y1 - y0) / h, 2)]
    return list(out.values())


def one(content: dict, assets_dir: Path | None, n: int, index: int = 0) -> scene.Scene:
    """La diapositiva `n` (la única que trae `content`) con el pie y el número que le tocan en la presentación entera; `index`, su número de separador."""
    s = items(content, assets_dir)[0]["section"]
    if index and s.get("variant") == "section":
        s["index"] = index
    portada = s.get("layout_id") in ("hero", "quote_full")
    return scene.compose(s, style(content), lang=str(content.get("lang") or "es"), footer="" if portada else footer(content), page="" if n == 0 and portada else str(n + 1), id=f"s{n + 1}")
