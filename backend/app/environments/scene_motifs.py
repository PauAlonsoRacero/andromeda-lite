"""scene_motifs.py — lo que viste una diapositiva sin decir nada: fondos plenos, paneles y formas de cada tema."""
from __future__ import annotations

import math

from app.environments.color import contrast, mix
from app.environments.design_system import Style

MOTIVO = {"editorial_paper": "arcos", "executive_dark": "diagonal", "swiss_minimal": "bloques", "tech_slate": "diagonal", "academic_serif": "filetes", "ocean_brief": "arcos",
          "forest_growth": "arcos", "aubergine_studio": "bloques", "signal_ink": "diagonal"}
DECORADO = ("adorno", "motivo", "tarjeta", "panel", "margen")                       # nombres de capa que visten y no dicen nada: no cuentan como contenido


def deep(st: Style) -> dict[str, str]:
    """Colores de una vista a sangre (portada, separador, cita): el primario del tema de fondo; si el tema ya es oscuro, su propio fondo."""
    c = st.colors
    if st.dark:
        return {"bg": c["background"], "ink": c["text"], "soft": c["muted"], "mark": c["primary"], "tint": mix(c["background"], c["primary"], 0.22), "tint2": mix(c["background"], c["primary"], 0.5)}
    bg, ink_ = c["primary"], c["on-primary"]
    soft = next((m for t in (0.25, 0.15, 0.08) if contrast(m := mix(ink_, bg, t), bg) >= 4.6), ink_)
    mark = next((m for m in (mix(c["accent"], ink_, 0.45), mix(c["accent"], ink_, 0.7)) if contrast(m, bg) >= 3), ink_)
    return {"bg": bg, "ink": ink_, "soft": soft, "mark": mark, "tint": mix(bg, ink_, 0.12), "tint2": mix(bg, ink_, 0.28)}


def panel(st: Style) -> dict[str, str]:
    """Colores del panel lateral del índice."""
    d, c = deep(st), st.colors
    fondo = d["bg"] if not st.dark else mix(c["background"], c["primary"], 0.3)
    tinta = d["ink"] if contrast(d["ink"], fondo) >= 4.5 else c["text"]
    return {"bg": fondo, "ink": tinta, "tint": mix(fondo, tinta, 0.14)}


def _poly(c, name: str, pts: list[tuple[float, float]], fill: str) -> None:
    pts = [(min(max(x, 0), c.w), min(max(y, 0), c.h)) for x, y in pts]
    x0, y0, x1, y1 = min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)
    if x1 - x0 < 1 or y1 - y0 < 1:
        return
    n = [v for x, y in [*pts, pts[0]] for v in (round((x - x0) / (x1 - x0) * 1000, 1), round((y - y0) / (y1 - y0) * 1000, 1))]
    c.add(name, type="path", closed=True, x=x0, y=y0, w=x1 - x0, h=y1 - y0, points=n, fill=fill, stroke="none", strokeWidth=0)


def _disc(c, cx: float, cy: float, r: float, fill: str, a: float = 0, b: float = 360) -> None:
    n = 48
    pts = [(cx + r * math.cos(math.radians(a + (b - a) * i / n)), cy + r * math.sin(math.radians(a + (b - a) * i / n))) for i in range(n + 1)]
    _poly(c, "motivo", pts if b - a >= 360 else [(cx, cy), *pts], fill)


def _motif(c, d: dict, seed: str = "") -> None:
    """Composición geométrica de una portada, siempre en el tercio derecho (o abajo en vertical) y dentro del lienzo."""
    kind = MOTIVO.get(c.st.theme, "arcos")
    w, h = c.w, c.h
    x0, y0, ww, hh = (0, h * 0.72, w, h * 0.28) if c.tall else (w * 0.72, 0, w * 0.28, h)
    if kind == "arcos":
        r = min(ww, hh) if c.tall else ww
        if c.tall:
            _disc(c, w, h, r * 1.0, d["tint"], 180, 270)
            _disc(c, w - r, h, r * 0.62, d["tint2"], 180, 360)
            _disc(c, w - r * 0.32, h - r * 0.32, r * 0.16, d["mark"])
        else:
            _disc(c, w, 0, r, d["tint"], 90, 180)
            _disc(c, w, h, r * 1.02, d["tint2"], 180, 270)
            _disc(c, w - r, h, r * 0.62, d["tint"], 180, 360)
            _disc(c, w - r * 0.36, h * 0.5, r * 0.17, d["mark"])
    elif kind == "bloques":
        n, m = (8, 3) if c.tall else (4, 8)
        lado = min(ww / n, hh / m)
        ox, oy = w - lado * n, h - lado * m if c.tall else 0
        for i in range(n):
            for j in range(m + (0 if c.tall else 1)):
                k = (i * 7 + j * 5 + i * j * 3 + len(seed)) % 11
                fill = {0: d["tint2"], 3: d["tint"], 5: d["tint2"], 7: d["mark"] if (i + j) % 3 == 0 else d["tint"], 9: d["tint"]}.get(k)
                if fill and oy + j * lado < h - 1:
                    c.rect("motivo", ox + i * lado, oy + j * lado, lado, min(lado, h - oy - j * lado), fill)
    elif kind == "diagonal":
        paso = ww * 0.36 if not c.tall else w * 0.2
        sesgo = hh * 0.42 if not c.tall else hh * 0.8
        for i, col in enumerate((d["tint"], d["tint2"], d["mark"])):
            a = (x0 if not c.tall else w * 0.4) + i * paso
            ancho = paso * (0.82 if i < 2 else 0.3)
            pts = [(a + sesgo, y0), (a + sesgo + ancho, y0), (a + ancho, y0 + hh), (a, y0 + hh)]
            _poly(c, "motivo", _recorta(pts, w), col)
    else:
        n = 9
        for i in range(n):
            if c.tall:
                yy = y0 + hh * (i + 0.5) / n
                c.rect("motivo", w * (0.1 + 0.07 * i), yy, w * (0.9 - 0.07 * i), max(2, 3 * c.k), d["mark"] if i == 4 else d["tint2"])
            else:
                xx = x0 + ww * (i + 0.5) / n
                alto = h * (0.35 + 0.5 * abs(math.sin(i * 0.9 + 0.6)))
                c.rect("motivo", xx, h - alto, max(2, 4 * c.k), alto, d["mark"] if i == 4 else d["tint2"])


def _recorta(pts: list[tuple[float, float]], w: float) -> list[tuple[float, float]]:
    """Polígono cortado por el borde derecho (sin aplastarlo contra él)."""
    out = []
    for i, p in enumerate(pts):
        q = pts[(i + 1) % len(pts)]
        if p[0] <= w:
            out.append(p)
        if (p[0] <= w) != (q[0] <= w):
            t = (w - p[0]) / (q[0] - p[0])
            out.append((w, p[1] + (q[1] - p[1]) * t))
    return out or [(w - 2, pts[0][1]), (w, pts[0][1]), (w, pts[2][1])]
