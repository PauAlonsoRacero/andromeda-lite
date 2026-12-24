"""design_guard.py — lo que se puede comprobar de un diseño sin preguntar a nadie: daltonismo, grises, contraste, solapes, márgenes y tamaños
de pantalla. Recibe lienzos (capas), cajas del DOM o HTML; devuelve hallazgos y una nota de 0 a 10. Solo Pillow."""
from __future__ import annotations

import io
import math
import re
from functools import lru_cache

from app.environments.color import contrast, hex6, luminance, mix, rgb
from app.environments.layers import _font, primitives

VIEWPORTS = {"desktop": 1440, "tablet": 768, "mobile": 390}
# Machado, Oliveira y Fernandes (2009), severidad 1,0, sobre RGB LINEAL.
_CVD = {"protanopia": ((0.152286, 1.052583, -0.204868), (0.114503, 0.786281, 0.099216), (-0.003882, -0.048116, 1.051998)),
        "deuteranopia": ((0.367322, 0.860646, -0.227968), (0.280085, 0.672501, 0.047413), (-0.011820, 0.042940, 0.968881)),
        "tritanopia": ((1.255528, -0.076749, -0.178779), (-0.078411, 0.930809, 0.147602), (0.004733, 0.691367, 0.303900))}
SIMULATIONS = (*_CVD, "grayscale")
MIN_DELTA_E = 11.0                                       # por debajo, dos series de un gráfico se confunden de un vistazo


def _lin(v: float) -> float:
    return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4


def _srgb(v: float) -> float:
    v = min(1.0, max(0.0, v))
    return v * 12.92 if v <= 0.0031308 else 1.055 * v ** (1 / 2.4) - 0.055


def _sim(r: float, g: float, b: float, kind: str) -> tuple[float, float, float]:
    x = [_lin(v) for v in (r, g, b)]
    if kind == "grayscale":
        y = _srgb(0.2126 * x[0] + 0.7152 * x[1] + 0.0722 * x[2])
        return y, y, y
    return tuple(_srgb(sum(m * v for m, v in zip(row, x, strict=True))) for row in _CVD[kind])


def simulate_color(h: str, kind: str) -> str:
    if kind not in SIMULATIONS:
        raise ValueError(f"simulación desconocida «{kind}» (hay: {', '.join(SIMULATIONS)})")
    return "#" + "".join(f"{round(v * 255):02x}" for v in _sim(*(v / 255 for v in rgb(h)), kind))


@lru_cache(maxsize=4)
def _lut(kind: str):
    from PIL import ImageFilter
    return ImageFilter.Color3DLUT.generate(33, lambda r, g, b: _sim(r, g, b, kind))


def simulate(img, kind: str):
    """La imagen como la ve una persona con esa daltonía (o en grises). Conserva la transparencia."""
    if kind not in SIMULATIONS:
        raise ValueError(f"simulación desconocida «{kind}» (hay: {', '.join(SIMULATIONS)})")
    out = img.convert("RGB").filter(_lut(kind))
    if img.mode in ("RGBA", "LA"):
        out.putalpha(img.getchannel("A"))
    return out


def _lab(h: str) -> tuple[float, float, float]:
    r, g, b = (_lin(v / 255) for v in rgb(h))
    x, y, z = (0.4124 * r + 0.3576 * g + 0.1805 * b) / 0.95047, 0.2126 * r + 0.7152 * g + 0.0722 * b, (0.0193 * r + 0.1192 * g + 0.9505 * b) / 1.08883
    f = [v ** (1 / 3) if v > 0.008856 else 7.787 * v + 16 / 116 for v in (x, y, z)]
    return 116 * f[1] - 16, 500 * (f[0] - f[1]), 200 * (f[1] - f[2])


def delta_e(a: str, b: str) -> float:
    return math.dist(_lab(a), _lab(b))


def confusable(colors: list[str], kinds: tuple[str, ...] = tuple(_CVD), limit: float = MIN_DELTA_E) -> list[dict]:
    """Pares de colores que dejan de distinguirse en cada simulación."""
    cs = list(dict.fromkeys(c for c in map(hex6, colors) if c))
    out = []
    for k in kinds:
        sim = [simulate_color(c, k) for c in cs]
        out += [{"vision": k, "a": cs[i], "b": cs[j], "delta_e": round(delta_e(sim[i], sim[j]), 1)} for i in range(len(cs)) for j in range(i + 1, len(cs)) if delta_e(sim[i], sim[j]) < limit]
    return out


# ── lienzos ──
def _f(rule: str, where: str, message: str, severity: str = "error", **ev) -> dict:
    return {"rule": rule, "severity": severity, "where": where, "message": message, **ev}


finding = _f


def text_box(ly: dict) -> tuple[float, float, float, float]:
    """Caja que ocupa de verdad un texto (no la que tiene asignada)."""
    size = float(ly.get("fontSize", 48))
    f = _font(size, ly.get("fontWeight") == "bold", ly.get("font", "sans"), str(ly.get("text", "")))
    ls = str(ly.get("text", "")).split("\n")
    w = max(f.getlength(t) for t in ls)
    x = ly["x"] + {"left": 0, "center": (ly["w"] - w) / 2, "right": ly["w"] - w}[ly.get("align", "left")]
    return x, ly["y"], w, len(ls) * size * 1.25


def _over(a, b) -> float:
    """Parte de la caja menor tapada por la otra."""
    w, h = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0]), min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    return max(0.0, w) * max(0.0, h) / max(1.0, min(a[2] * a[3], b[2] * b[3])) if w > 0 and h > 0 else 0.0


def _behind(board: dict, prim: list[dict], k: int, box) -> list[str] | None:
    """Colores que hay detrás de un texto: el fondo o la última forma opaca que lo contiene. None si detrás hay una imagen (se mide en píxeles)."""
    cx, cy = box[0] + box[2] / 2, box[1] + box[3] / 2
    for ly in reversed(prim[:k]):
        if not (ly["x"] <= cx <= ly["x"] + ly["w"] and ly["y"] <= cy <= ly["y"] + ly["h"]):
            continue
        if ly["type"] == "image":
            return None
        if ly["type"] in ("rect", "ellipse") or (ly["type"] == "path" and ly.get("closed")):
            c = hex6(ly.get("fill", "#3b5bdb"))
            if c:
                op = float(ly.get("opacity", 1))
                return [c if op >= 0.99 else mix(hex6(board.get("background")) or "#ffffff", c, op)]
    return [hex6(board.get("background")) or "#ffffff"]


def _pixels(board: dict, k: int, prim: list[dict], box) -> list[str]:
    """Fondo real bajo un texto colocado sobre una imagen: los tonos claro y oscuro de esa zona."""
    from PIL import Image

    from app.environments.layers import render_png
    esc = min(1.0, 640 / max(board["width"], board["height"]))
    im = Image.open(io.BytesIO(render_png({**board, "layers": prim[:k]}, esc))).convert("RGB")
    z = [round(v * esc) for v in (box[0], box[1], box[0] + box[2], box[1] + box[3])]
    z = im.crop((max(0, z[0]), max(0, z[1]), max(z[0] + 1, z[2]), max(z[1] + 1, z[3]))).resize((12, 8), Image.BOX)
    px = sorted(((luminance(p), p) for p in z.getdata()), key=lambda q: q[0])
    return ["#" + "".join(f"{v:02x}" for v in px[i][1]) for i in (len(px) // 10, -1 - len(px) // 10)]


def audit_board(board: dict, *, min_px: float | None = None, native: set[str] = frozenset()) -> list[dict]:
    """Contraste, textos que se salen, textos encima de otros, letra ilegible y colores confundibles."""
    out, prim = [], primitives(board.get("layers"))
    w, h = board["width"], board["height"]
    legible = min_px if min_px is not None else max(9.0, 11 * min(w / 1280, h / 720) if w >= h else 11 * w / 720)
    textos = [(k, ly, text_box(ly)) for k, ly in enumerate(prim) if ly["type"] == "text" and str(ly.get("text", "")).strip() and not ly.get("rotation")]
    for k, ly, box in textos:
        if box[0] < -1 or box[1] < -1 or box[0] + box[2] > w + 1 or box[1] + box[3] > h + 1:
            out.append(_f("overflow", ly["id"], "el texto se sale del lienzo", text=ly["text"][:60]))
        size = float(ly.get("fontSize", 48))
        if size < legible:
            out.append(_f("small_text", ly["id"], f"letra de {size:g} px: no se lee a este tamaño (mínimo {legible:.0f})", "warn", value=size))
        fondos = _behind(board, prim, k, box) or _pixels(board, k, prim, box)
        tinta = hex6(ly.get("color", "#111111")) or "#111111"
        r = min(contrast(tinta, b) for b in fondos)
        grande = size >= 24 or (size >= 18.66 and ly.get("fontWeight") == "bold")
        if r < (3.0 if grande else 4.5):
            out.append(_f("contrast", ly["id"], f"contraste {r:.2f}:1 (mínimo {'3' if grande else '4,5'}:1)", ratio=round(r, 2), text=ly["text"][:60]))
    for i, (_, a, ba) in enumerate(textos):
        for _, b, bb in textos[i + 1:]:
            if a["id"] != b["id"] and _over(ba, bb) > 0.12:
                out.append(_f("overlap", a["id"], "dos textos se pisan", other=b["id"], text=f"{a['text'][:30]} / {b['text'][:30]}"))
    return out


# ── pantallas ──
def audit_boxes(boxes: list[dict], viewport: int, height: int | None = None) -> list[dict]:
    """Cajas medidas en el DOM {id?, x, y, w, h, scrollWidth?, clientWidth?} a un ancho de ventana: qué se sale."""
    out = []
    for i, b in enumerate(boxes):
        if not isinstance(b, dict) or not all(isinstance(b.get(k), (int, float)) for k in ("x", "y", "w", "h")):
            continue
        donde = str(b.get("id") or b.get("tag") or i)[:80]
        if b["x"] + b["w"] > viewport + 1 or b["x"] < -1:
            out.append(_f("overflow", donde, f"se sale {max(b['x'] + b['w'] - viewport, -b['x']):.0f} px a {viewport} px de ancho", viewport=viewport))
        elif b.get("scrollWidth", 0) > b.get("clientWidth", 1e9) + 1 and not b.get("scrolls"):
            out.append(_f("overflow", donde, f"su contenido se corta a {viewport} px de ancho", viewport=viewport))
    return out


_PX = re.compile(r"(?<![\w-])(min-width|width)\s*:\s*([\d.]+)(px|rem|em|vw)", re.I)
_COLS = re.compile(r"grid-template-columns\s*:\s*([^;}]+)", re.I)
_MAXW = re.compile(r"(?<![\w-])max-width\s*:\s*(100%|100vw|min\()", re.I)


def _px(v: str, u: str, vw: int) -> float:
    return float(v) * {"px": 1, "rem": 16, "em": 16, "vw": vw / 100}[u.lower()]


def _decl_overflow(decl: str, vw: int) -> str | None:
    for m in _PX.finditer(decl):
        ancho = _px(m.group(2), m.group(3), vw)
        if ancho > vw + 0.5 and not (m.group(1).lower() == "width" and _MAXW.search(decl)):
            return f"{m.group(1).lower()}: {m.group(2)}{m.group(3)}"
    for m in _COLS.finditer(decl):
        v = m.group(1)
        if "auto-f" in v:
            mm = re.search(r"minmax\(\s*([\d.]+)(px|rem|em)", v)
            if mm and _px(mm.group(1), mm.group(2), vw) > vw:
                return f"grid-template-columns: {v.strip()[:60]}"
            continue
        fijo = sum(_px(a, b, vw) for a, b in re.findall(r"(?<![\w.(])([\d.]+)(px|rem|em|vw)\b", re.sub(r"minmax\([^)]*\)", lambda q: re.sub(r",.*", "", q.group(0)[7:]), v)))
        if fijo > vw:
            return f"grid-template-columns: {v.strip()[:60]}"
    return None


def _rules(css: str, vw: int):
    """(selector, declaraciones) que se aplican a ese ancho, entrando en los @media que tocan."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    i = 0
    while i < len(css):
        a = css.find("{", i)
        if a < 0:
            return
        sel, n, j = css[i:a].strip(), 1, a + 1
        while j < len(css) and n:
            n += {"{": 1, "}": -1}.get(css[j], 0)
            j += 1
        body = css[a + 1:j - 1]
        if sel.startswith("@media"):
            lo = [_px(v, u, vw) for v, u in re.findall(r"min-width\s*:\s*([\d.]+)(px|rem|em)", sel)]
            hi = [_px(v, u, vw) for v, u in re.findall(r"max-width\s*:\s*([\d.]+)(px|rem|em)", sel)]
            if "print" not in sel and all(vw >= v for v in lo) and all(vw <= v for v in hi):
                yield from _rules(body, vw)
        elif not sel.startswith("@"):
            yield sel, body
        i = j


def audit_html(html: str, viewport: int) -> list[dict]:
    """Desbordes que se ven en el propio HTML/CSS, sin navegador: anchos fijos, retículas rígidas, tablas anchas sin desplazamiento y palabras
    imposibles de partir. La medida exacta la hace la interfaz con `audit_boxes`; esto avisa también desde el agente y la línea de órdenes."""
    from lxml import html as lh
    css = " ".join(re.findall(r"<style[^>]*>(.*?)</style>", html, re.S | re.I))
    root = lh.fromstring(f"<div>{html}</div>")
    ganan: dict[str, str] = {}
    for sel, body in _rules(css, viewport):                       # la última regla de cada selector manda sobre la anterior
        ganan[sel] = ganan.get(sel, "") + ";" + body
    out = []
    for sel, body in ganan.items():
        limpio = {}
        for d in body.split(";"):
            if ":" in d:
                k, v = d.split(":", 1)
                limpio[k.strip().lower()] = v
        if why := _decl_overflow(";".join(f"{k}:{v}" for k, v in limpio.items()), viewport):
            out.append(_f("overflow", sel[:80], f"«{why}» no cabe a {viewport} px", viewport=viewport))
    libre = any("overflow" in b and re.search(r"overflow(-x)?\s*:\s*(auto|scroll)", b) for b in ganan.values())
    parte = "overflow-wrap" in css or "word-break" in css
    for el in root.iter():
        if not isinstance(el.tag, str) or el.tag in ("style", "script"):
            continue
        st = el.get("style") or ""
        donde = el.get("id") or el.tag
        if why := _decl_overflow(st, viewport):
            out.append(_f("overflow", donde, f"«{why}» no cabe a {viewport} px", viewport=viewport))
        if el.tag in ("img", "canvas", "svg", "table") and (el.get("width") or "").isdigit() and int(el.get("width")) > viewport and "max-width" not in css:
            out.append(_f("overflow", donde, f"<{el.tag}> de {el.get('width')} px sin «max-width»", viewport=viewport))
        if el.tag == "table":
            fila = max((sum(max((len(p) for p in (c.text_content() or "").split()), default=1) * 7.5 + 20 for c in tr if c.tag in ("td", "th")) for tr in el.iter("tr")), default=0)
            if fila > viewport - 24 and not libre and "overflow" not in "".join((a.get("style") or "") for a in el.iterancestors()):
                out.append(_f("overflow", donde, f"la tabla necesita unos {fila:.0f} px y no se puede desplazar", viewport=viewport))
        if not parte and el.text:
            larga = max((len(p) for p in el.text.split()), default=0)
            if larga * 8 > viewport - 32:
                out.append(_f("overflow", donde, f"palabra de {larga} letras que no se parte", "warn", viewport=viewport))
    return out


def audit_viewports(html: str, widths: dict[str, int] | None = None) -> dict[str, list[dict]]:
    return {name: audit_html(html, w) for name, w in (widths or VIEWPORTS).items()}


def score(findings: list[dict]) -> float:
    """Nota de 0 a 10: 1,5 por error y 0,5 por aviso; la misma regla repetida pesa la mitad cada vez."""
    pena, vistos = 0.0, {}
    for f in findings:
        n = vistos.get(f["rule"], 0)
        vistos[f["rule"]] = n + 1
        pena += (1.5 if f["severity"] == "error" else 0.5) * 0.5 ** n
    return round(max(0.0, 10 - pena), 1)
