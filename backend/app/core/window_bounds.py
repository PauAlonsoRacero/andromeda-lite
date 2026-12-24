"""core/window_bounds.py — PMN-027: restaurar los límites de la ventana en un área VISIBLE (función pura, espejo de
`frontend/src/services/display.js::restoreBounds`). Para que el shell de escritorio (`desktop.py`, otro dueño) lo llame con las
áreas de trabajo de los monitores conectados ahora; este módulo no consulta ningún SO ni toca ventanas.

saved: {x,y,width,height} | None · areas: [{x,y,width,height,primary?}]. Sin áreas válidas → None (el llamante decide; no se inventa).
"""
from __future__ import annotations

import math


def _ok(a) -> bool:
    try:
        return all(math.isfinite(float(a[k])) for k in ("x", "y", "width", "height")) and a["width"] > 0 and a["height"] > 0
    except (TypeError, KeyError, ValueError):
        return False


def restore_bounds(saved, areas, *, min_width=640, min_height=480, fallback=(1280, 800)) -> dict | None:
    lista = [a for a in (areas or []) if _ok(a)]
    if not lista:
        return None
    principal = next((a for a in lista if a.get("primary")), lista[0])
    valid = _ok(saved)
    w0, h0 = (saved["width"], saved["height"]) if valid else fallback

    def solape(a) -> float:
        if not valid:
            return 0.0
        return (max(0, min(saved["x"] + saved["width"], a["x"] + a["width"]) - max(saved["x"], a["x"])) *
                max(0, min(saved["y"] + saved["height"], a["y"] + a["height"]) - max(saved["y"], a["y"])))

    area, mejor = principal, 0.0
    for a in lista:
        o = solape(a)
        if o > mejor:
            mejor, area = o, a
    width = min(max(w0, min(min_width, area["width"])), area["width"])
    height = min(max(h0, min(min_height, area["height"])), area["height"])
    cx = saved["x"] if valid and mejor > 0 else area["x"] + (area["width"] - width) / 2
    cy = saved["y"] if valid and mejor > 0 else area["y"] + (area["height"] - height) / 2
    x = round(min(max(cx, area["x"]), area["x"] + area["width"] - width))
    y = round(min(max(cy, area["y"]), area["y"] + area["height"] - height))
    out = {"x": x, "y": y, "width": round(width), "height": round(height)}
    return {**out, "changed": (not valid) or any(out[k] != saved[k] for k in out), "moved_to_primary": area is principal and mejor == 0}
