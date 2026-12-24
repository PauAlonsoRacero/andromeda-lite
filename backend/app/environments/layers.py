"""design_layers.py — Diseño tipo lienzo (Canva): un artboard puede llevar `layers` (formas, texto, imágenes, líneas) y `background`.
El SVG del artboard se GENERA en el servidor a partir de las capas (nunca se acepta el SVG del cliente para un artboard con capas),
y PNG y PDF se dibujan directamente desde las capas. Todo valor se valida: colores #rrggbb, números acotados, imágenes solo data:."""
from __future__ import annotations

import base64
import io
import math
import re

from lxml import etree

from app.environments import asset_kit

MAX_LAYERS = 300
MAX_IMAGE_B64 = 2_000_000
TYPES = ("rect", "ellipse", "text", "image", "line", "path", "badge", "icon")
MAX_POINTS = 1000                                  # «path» (lápiz): x,y alternos normalizados 0..1000 dentro de la caja
FONTS = {"sans": "Helvetica, Arial, sans-serif", "serif": "Georgia, 'Times New Roman', serif", "mono": "Menlo, Consolas, monospace"}
# Tamaños de publicación habituales. «ig_post» e «ig_story» comparten medida con los nombres antiguos, que se conservan.
PRESETS = {"ig_post": (1080, 1350), "ig_story": (1080, 1920), "linkedin_card": (1200, 627), "youtube_thumb": (1280, 720), "poster_a4": (794, 1123)}
MAX_PNG_PIXELS = 60_000_000
SIZES = {"post": (1080, 1080), "historia": (1080, 1920), "a4": (794, 1123), "presentacion": (1920, 1080)}
_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")
_ID = re.compile(r"^[A-Za-z0-9_-]{1,24}$")
_IMG = re.compile(r"^data:image/(png|jpeg|gif|webp);base64,[A-Za-z0-9+/=]+$")
_NUM = {"x": (-10000, 10000), "y": (-10000, 10000), "w": (0, 10000), "h": (0, 10000), "rotation": (-360, 360), "strokeWidth": (0, 200),
        "radius": (0, 2000), "opacity": (0, 1), "fontSize": (4, 500)}
_KEYS = set(_NUM) | {"id", "type", "fill", "stroke", "color", "text", "fontWeight", "align", "font", "src", "name", "locked", "points", "closed", "icon"}


def _color_ok(v) -> bool:
    return v == "none" or (isinstance(v, str) and bool(_COLOR.match(v)))


def check_layers(layers) -> list[str]:
    """Errores exactos de una lista de capas (vacía si es válida)."""
    if not isinstance(layers, list):
        return ["«layers» debe ser una lista"]
    if len(layers) > MAX_LAYERS:
        return [f"máximo {MAX_LAYERS} capas"]
    errs, seen = [], set()
    for i, ly in enumerate(layers):
        p = f"capa {i}"
        if not isinstance(ly, dict):
            errs.append(f"{p}: debe ser un objeto")
            continue
        extra = set(ly) - _KEYS
        if extra:
            errs.append(f"{p}: campos no permitidos {sorted(extra)}")
        if not _ID.match(str(ly.get("id", ""))) or ly["id"] in seen:
            errs.append(f"{p}: «id» único (letras, números, - o _)")
        else:
            seen.add(ly["id"])
        if ly.get("type") not in TYPES:
            errs.append(f"{p}: «type» debe ser uno de {list(TYPES)}")
        for k, (lo, hi) in _NUM.items():
            if k in ly and (isinstance(ly[k], bool) or not isinstance(ly[k], (int, float)) or not lo <= ly[k] <= hi or math.isnan(ly[k])):
                errs.append(f"{p}: «{k}» entre {lo} y {hi}")
        for k in ("x", "y", "w", "h"):
            if k not in ly:
                errs.append(f"{p}: falta «{k}»")
        for k in ("fill", "stroke", "color"):
            if k in ly and not _color_ok(ly[k]):
                errs.append(f"{p}: «{k}» debe ser #rrggbb o none")
        if "text" in ly and (not isinstance(ly["text"], str) or len(ly["text"]) > 5000):
            errs.append(f"{p}: «text» texto de hasta 5000 caracteres")
        if "name" in ly and (not isinstance(ly["name"], str) or len(ly["name"]) > 60):
            errs.append(f"{p}: «name» de hasta 60 caracteres")
        if ly.get("fontWeight", "normal") not in ("normal", "bold"):
            errs.append(f"{p}: «fontWeight» normal|bold")
        if ly.get("align", "left") not in ("left", "center", "right"):
            errs.append(f"{p}: «align» left|center|right")
        if ly.get("font", "sans") not in FONTS:
            errs.append(f"{p}: «font» debe ser una de {list(FONTS)}")
        if ly.get("type") == "image":
            src = ly.get("src")
            if not isinstance(src, str) or len(src) > MAX_IMAGE_B64 or not _IMG.match(src):
                errs.append(f"{p}: una imagen necesita «src» data:image/...;base64 (máx. 2 MB)")
        elif "src" in ly:
            errs.append(f"{p}: «src» solo en imágenes")
        if ly.get("type") == "path":
            pts = ly.get("points")
            if (not isinstance(pts, list) or len(pts) < 4 or len(pts) > MAX_POINTS or len(pts) % 2
                    or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= 1000 for v in pts)):
                errs.append(f"{p}: un trazo necesita «points» (pares x,y entre 0 y 1000; máx. {MAX_POINTS} números)")
        elif "points" in ly:
            errs.append(f"{p}: «points» solo en trazos")
        if "closed" in ly and (ly.get("type") != "path" or not isinstance(ly["closed"], bool)):
            errs.append(f"{p}: «closed» true|false, solo en trazos")
        if ly.get("type") == "icon":
            if ly.get("icon") not in ICONS:
                errs.append(f"{p}: «icon» debe ser uno de {list(ICONS)}")
        elif "icon" in ly:
            errs.append(f"{p}: «icon» solo en iconos")
    return errs[:5]


def _arc(cx: float, cy: float, r: float, a: float = 0, b: float = 360, n: int = 24) -> list[float]:
    out: list[float] = []
    for i in range(n + 1):
        t = math.radians(a + (b - a) * i / n)
        out += [round(cx + r * math.cos(t), 1), round(cy + r * math.sin(t), 1)]
    return out


# Iconos de trazo propios (sin fuentes ni dependencias): líneas sobre una caja de 1000 × 1000.
ICONS: dict[str, list[list[float]]] = {
    "check": [[170, 530, 400, 760, 840, 260]],
    "arrow": [[130, 500, 870, 500], [590, 220, 870, 500, 590, 780]],
    "star": [[v for i in range(11) for v in (round(500 + (430 if i % 2 == 0 else 180) * math.sin(math.pi * i / 5), 1), round(520 - (430 if i % 2 == 0 else 180) * math.cos(math.pi * i / 5), 1))]],
    "bolt": [[560, 90, 220, 560, 480, 560, 430, 910, 780, 420, 520, 420, 560, 90]],
    "clock": [_arc(500, 500, 400), [500, 260, 500, 500, 670, 600]],
    "calendar": [[130, 200, 870, 200, 870, 870, 130, 870, 130, 200], [130, 410, 870, 410], [330, 110, 330, 280], [670, 110, 670, 280]],
    "pin": [[*_arc(500, 400, 290, 150, 390), 500, 920, 249, 545], _arc(500, 400, 105)],
    "mail": [[110, 220, 890, 220, 890, 780, 110, 780, 110, 220], [110, 250, 500, 560, 890, 250]],
    "phone": [[300, 90, 700, 90, 700, 910, 300, 910, 300, 90], [450, 800, 550, 800]],
    "globe": [_arc(500, 500, 400), [100, 500, 900, 500], [500, 100, 660, 300, 700, 500, 660, 700, 500, 900], [500, 100, 340, 300, 300, 500, 340, 700, 500, 900]],
    "user": [_arc(500, 320, 200), _arc(500, 930, 370, 180, 360)],
    "chart": [[120, 120, 120, 880, 880, 880], [320, 880, 320, 560], [540, 880, 540, 380], [760, 880, 760, 220]],
    "shield": [[500, 90, 850, 220, 850, 520, 720, 760, 500, 910, 280, 760, 150, 520, 150, 220, 500, 90], [340, 500, 460, 620, 670, 380]],
    "play": [[260, 140, 820, 500, 260, 860, 260, 140]],
} | asset_kit.ICONS


def primitives(layers: list[dict]) -> list[dict]:
    """Capas dibujables: una etiqueta es su fondo y su texto; un icono, sus trazos. Comparten centro, así que girar el conjunto cuadra."""
    out = []
    for ly in layers or []:
        t = ly.get("type")
        base = {k: ly[k] for k in ("x", "y", "w", "h", "rotation", "opacity") if k in ly}
        if t == "badge":
            size = float(ly.get("fontSize", 24))
            alto = size * 1.25
            out.append({**base, "id": ly["id"], "type": "rect", "fill": ly.get("fill", "#3b5bdb"), "stroke": ly.get("stroke", "none"),
                        "strokeWidth": ly.get("strokeWidth", 0), "radius": min(float(ly.get("radius", ly["h"] / 2)), ly["h"] / 2, ly["w"] / 2)})
            out.append({**base, "id": ly["id"], "type": "text", "y": ly["y"] + (ly["h"] - alto) / 2, "h": alto, "text": ly.get("text", ""), "fontSize": size, "align": "center",
                        "color": ly.get("color", "#ffffff"), "font": ly.get("font", "sans"), "fontWeight": ly.get("fontWeight", "bold")})
        elif t == "icon":
            trazo = ly.get("stroke") if ly.get("stroke", "none") != "none" else ly.get("color", "#111111")
            out += [{**base, "id": ly["id"], "type": "path", "points": pts, **({"closed": True} if pts[:2] == pts[-2:] else {}), "fill": ly.get("fill", "none"), "stroke": trazo, "strokeWidth": ly.get("strokeWidth") or max(2, min(ly["w"], ly["h"]) * 0.07)}
                    for pts in ICONS[ly["icon"]]]
        else:
            out.append(ly)
    return out


def _num(v: float) -> str:
    return f"{float(v):.2f}".rstrip("0").rstrip(".")


def path_points(ly: dict) -> list[tuple[float, float]]:
    """Puntos absolutos de un trazo: los «points» van normalizados 0..1000 dentro de la caja (mover/redimensionar no los toca)."""
    x, y, w, h = float(ly["x"]), float(ly["y"]), float(ly["w"]), float(ly["h"])
    pts = ly.get("points") or []
    return [(x + pts[i] / 1000 * w, y + pts[i + 1] / 1000 * h) for i in range(0, len(pts) - 1, 2)]


def svg_from_board(board: dict) -> str:
    """SVG del artboard construido con lxml (los textos se escapan solos). Sin scripts, sin red: solo formas, texto e imágenes data:."""
    w, h = int(board["width"]), int(board["height"])
    svg = etree.Element("svg", nsmap={None: "http://www.w3.org/2000/svg"})
    for k, v in (("viewBox", f"0 0 {w} {h}"), ("width", str(w)), ("height", str(h))):
        svg.set(k, v)
    bg = board.get("background") or "#ffffff"
    if _color_ok(bg) and bg != "none":
        etree.SubElement(svg, "rect", x="0", y="0", width=str(w), height=str(h), fill=bg)
    for ly in primitives(board.get("layers")):
        g = etree.SubElement(svg, "g")
        x, y, lw, lh = float(ly["x"]), float(ly["y"]), float(ly["w"]), float(ly["h"])
        if ly.get("rotation"):
            g.set("transform", f"rotate({_num(ly['rotation'])} {_num(x + lw / 2)} {_num(y + lh / 2)})")
        if "opacity" in ly and ly["opacity"] < 1:
            g.set("opacity", _num(ly["opacity"]))
        t = ly["type"]
        paint = {"fill": ly.get("fill", "#3b5bdb"), "stroke": ly.get("stroke", "none"), "stroke-width": _num(ly.get("strokeWidth", 0))}
        if t == "rect":
            el = etree.SubElement(g, "rect", x=_num(x), y=_num(y), width=_num(lw), height=_num(lh), **paint)
            if ly.get("radius"):
                el.set("rx", _num(ly["radius"]))
        elif t == "ellipse":
            etree.SubElement(g, "ellipse", cx=_num(x + lw / 2), cy=_num(y + lh / 2), rx=_num(lw / 2), ry=_num(lh / 2), **paint)
        elif t == "line":
            etree.SubElement(g, "line", x1=_num(x), y1=_num(y), x2=_num(x + lw), y2=_num(y + lh), stroke=ly.get("stroke") or ly.get("fill") or "#111111",
                             **{"stroke-width": _num(ly.get("strokeWidth", 4) or 4), "stroke-linecap": "round"})
        elif t == "path" and ly.get("closed"):
            etree.SubElement(g, "polygon", points=" ".join(f"{_num(a)},{_num(b)}" for a, b in path_points(ly)), **paint)
        elif t == "path":
            etree.SubElement(g, "polyline", points=" ".join(f"{_num(a)},{_num(b)}" for a, b in path_points(ly)), fill="none",
                             stroke=ly.get("stroke") if _color_ok(ly.get("stroke")) and ly.get("stroke") != "none" else "#111111",
                             **{"stroke-width": _num(ly.get("strokeWidth", 4) or 4), "stroke-linecap": "round", "stroke-linejoin": "round"})
        elif t == "image":
            etree.SubElement(g, "image", x=_num(x), y=_num(y), width=_num(lw), height=_num(lh), href=ly["src"],
                             preserveAspectRatio="xMidYMid slice")
        elif t == "text":
            size = float(ly.get("fontSize", 48))
            anchor = {"left": "start", "center": "middle", "right": "end"}[ly.get("align", "left")]
            tx = x if anchor == "start" else (x + lw / 2 if anchor == "middle" else x + lw)
            el = etree.SubElement(g, "text", x=_num(tx), y=_num(y + size), fill=ly.get("color", "#111111"),
                                  **{"font-size": _num(size), "font-family": FONTS[ly.get("font", "sans")],
                                     "font-weight": ly.get("fontWeight", "normal"), "text-anchor": anchor})
            for i, line in enumerate(str(ly.get("text", "")).split("\n")):
                ts = etree.SubElement(el, "tspan", x=_num(tx))
                if i:
                    ts.set("dy", _num(size * 1.25))
                ts.text = line
    return etree.tostring(svg, encoding="unicode")


def board_from_size(size: str, title: str = "") -> dict:
    """Artboard en blanco de una plantilla de tamaño (post, historia, a4, presentacion) con un título editable."""
    w, h = SIZES[size]
    layers = [{"id": "fondo", "type": "rect", "name": "Franja", "x": 0, "y": int(h * 0.72), "w": w, "h": int(h * 0.28), "fill": "#3b5bdb"},
              {"id": "titulo", "type": "text", "name": "Título", "x": int(w * 0.08), "y": int(h * 0.3), "w": int(w * 0.84), "h": int(h * 0.12),
               "text": title or "Tu título", "fontSize": max(24, round(min(w, h) * 0.08)), "fontWeight": "bold", "color": "#111111", "align": "left"}]
    b = {"id": "a1", "name": size.capitalize(), "kind": "svg", "width": w, "height": h, "background": "#ffffff", "layers": layers}
    b["source"] = svg_from_board(b)
    return b


def _decode(src: str) -> bytes:
    return base64.b64decode(src.split(",", 1)[1])


def _rgba(c: str, alpha: float = 1.0):
    return (int(c[1:3], 16), int(c[3:5], 16), int(c[5:7], 16), round(255 * alpha))


_CJK = re.compile(r"[\u2e80-\u9fff\uac00-\ud7af\uf900-\ufaff\uff00-\uffef]")
# Tipografías por familia para el PNG (Linux · macOS · Windows): Pillow las busca en las carpetas de fuentes de cada sistema.
_PNG_FONTS = {("sans", False): ("DejaVuSans.ttf", "Arial.ttf", "arial.ttf"), ("sans", True): ("DejaVuSans-Bold.ttf", "Arial Bold.ttf", "arialbd.ttf"),
              ("serif", False): ("DejaVuSerif.ttf", "Georgia.ttf", "georgia.ttf"), ("serif", True): ("DejaVuSerif-Bold.ttf", "Georgia Bold.ttf", "georgiab.ttf"),
              ("mono", False): ("DejaVuSansMono.ttf", "Menlo.ttc", "consola.ttf"), ("mono", True): ("DejaVuSansMono-Bold.ttf", "Courier New Bold.ttf", "consolab.ttf")}
_PNG_CJK = ("Arial Unicode.ttf", "PingFang.ttc", "Hiragino Sans GB.ttc", "msyh.ttc", "NotoSansCJK-Regular.ttc", "NotoSansCJKsc-Regular.otf", "wqy-zenhei.ttc")


def _font(size: float, bold: bool, family: str = "sans", text: str = ""):
    from PIL import ImageFont
    names = _PNG_FONTS.get((family, bool(bold)), ()) + _PNG_FONTS[("sans", bool(bold))]
    if _CJK.search(text):
        names = _PNG_CJK + names
    for name in names:
        try:
            return ImageFont.truetype(name, int(size))
        except OSError:
            continue
    try:
        return ImageFont.load_default(size=int(size))
    except TypeError:                                                               # Pillow < 10.1
        return ImageFont.load_default()


def wrap_text(texto: str, ancho: float, tam: float, bold: bool, font: str) -> tuple[list[str], bool]:
    """(líneas, ¿cabe cada palabra?) midiendo con la misma fuente del PNG y un margen, porque el navegador puede usar otra parecida."""
    f = _font(tam, bold, font, texto)
    lim, lineas, cur, cabe = ancho * .94, [], "", True
    for p in re.split(r"[ \t\r\n]+", texto.strip(" \t\r\n")):                  # el espacio duro no parte la línea
        cand = f"{cur} {p}".strip()
        if f.getlength(cand) <= lim or not cur:
            cabe = cabe and f.getlength(p) <= lim
            cur = cand
        else:
            lineas.append(cur)
            cabe = cabe and f.getlength(p) <= lim
            cur = p
    return [*lineas, cur] if cur else lineas, cabe


def fit(texto: str, ancho: float, alto: float, grande: float, chico: float, *, bold: bool = False, font: str = "sans", lineas: int = 4) -> tuple[str, int, int]:
    """(texto partido en líneas, tamaño, alto): el mayor tamaño con el que cabe."""
    tam = grande
    while True:
        ls, cabe = wrap_text(texto, ancho, tam, bold, font)
        h = len(ls) * tam * 1.25
        if (cabe and len(ls) <= lineas and h <= alto) or tam <= chico:
            return "\n".join(ls), int(tam), int(h)
        tam = max(chico, tam * .93)


def _cubrir(ly: dict, lw: int, lh: int, op: float = 1.0):
    """Imagen de la capa recortada para CUBRIR su caja (como `preserveAspectRatio="xMidYMid slice"` en el lienzo y el SVG)."""
    from PIL import Image
    pic = Image.open(io.BytesIO(_decode(ly["src"]))).convert("RGBA")
    sc = max(lw / pic.width, lh / pic.height)
    cw, ch = min(pic.width, lw / sc), min(pic.height, lh / sc)
    left, top = (pic.width - cw) / 2, (pic.height - ch) / 2
    pic = pic.resize((lw, lh), box=(left, top, left + cw, top + ch))
    if op < 1:
        pic.putalpha(pic.getchannel("A").point(lambda a: int(a * op)))
    return pic


def scaled(board: dict, k: float) -> dict:
    """El mismo artboard con todas las medidas multiplicadas: a 2x y 3x el texto y las formas se dibujan nítidos, no se estira el PNG."""
    if k == 1:
        return board
    med = ("x", "y", "w", "h", "strokeWidth", "radius", "fontSize")
    # lo que el dibujo pone por defecto también se escala
    fijo = {"text": {"fontSize": 48}, "line": {"strokeWidth": 4}, "path": {"strokeWidth": 4}}
    return {**board, "width": round(board["width"] * k), "height": round(board["height"] * k),
            "layers": [{**ly, **{m: v * k for m, v in {**fijo.get(ly["type"], {}), **{m: ly[m] for m in med if m in ly}}.items()}} for ly in primitives(board.get("layers"))]}


def render_png(board: dict, scale: float = 1) -> bytes:
    """PNG del artboard dibujado desde las capas con Pillow (la rotación se aplica capa a capa). `scale`: 1, 2 o 3."""
    from PIL import Image, ImageDraw
    if board["width"] * board["height"] * scale * scale > MAX_PNG_PIXELS:
        raise ValueError(f"el PNG tendría más de {MAX_PNG_PIXELS // 1_000_000} millones de píxeles: usa una escala menor")
    board = scaled(board, scale)
    w, h = int(board["width"]), int(board["height"])
    bg = board.get("background") or "#ffffff"
    img = Image.new("RGBA", (w, h), _rgba(bg) if _color_ok(bg) and bg != "none" else (255, 255, 255, 0))
    for ly in primitives(board.get("layers")):
        lw, lh = max(1, int(round(ly["w"]))), max(1, int(round(ly["h"])))
        pad = int(ly.get("strokeWidth", 4 if ly["type"] in ("line", "path") else 0) or 0)
        ex = ey = 0                                                                # margen extra SIMÉTRICO (el centro, y con él el giro, no cambia)
        f = None
        if ly["type"] == "text":                                                   # el texto que rebosa su caja se ve en el lienzo y en SVG/PDF: aquí se cortaba
            size = float(ly.get("fontSize", 48))
            f = _font(size, ly.get("fontWeight") == "bold", ly.get("font", "sans"), str(ly.get("text", "")))
            medir = ImageDraw.Draw(Image.new("L", (1, 1)))
            lines = str(ly.get("text", "")).split("\n")
            ex = int(min(4 * w, max(0, max(medir.textlength(line, font=f) for line in lines) - lw))) + 2
            ey = int(min(4 * h, max(0, len(lines) * size * 1.25 + size * 0.25 - lh))) + 2
        tile = Image.new("RGBA", (lw + 2 * (pad + ex), lh + 2 * (pad + ey)), (0, 0, 0, 0))
        d = ImageDraw.Draw(tile)
        op = float(ly.get("opacity", 1))
        fill = None if ly.get("fill", "#3b5bdb") == "none" else _rgba(ly.get("fill", "#3b5bdb"), op)
        stroke = None if ly.get("stroke", "none") == "none" else _rgba(ly["stroke"], op)
        box = [pad, pad, pad + lw - 1, pad + lh - 1]
        t = ly["type"]
        if t == "rect":
            d.rounded_rectangle(box, radius=int(ly.get("radius", 0) or 0), fill=fill, outline=stroke, width=pad or (1 if stroke else 0))
        elif t == "ellipse":
            d.ellipse(box, fill=fill, outline=stroke, width=pad or (1 if stroke else 0))
        elif t == "line":
            col = ly.get("stroke") if ly.get("stroke", "none") != "none" else ly.get("fill", "#111111")
            d.line([box[0], box[1], box[2], box[3]], fill=_rgba(col if _color_ok(col) and col != "none" else "#111111", op),
                   width=int(ly.get("strokeWidth", 4) or 4))
        elif t == "path" and ly.get("closed"):
            ox, oy = float(ly["x"]) - pad, float(ly["y"]) - pad
            d.polygon([(a - ox, b - oy) for a, b in path_points(ly)], fill=fill, outline=stroke, width=pad or (1 if stroke else 0))
        elif t == "path":
            col = ly.get("stroke") if _color_ok(ly.get("stroke")) and ly.get("stroke") != "none" else "#111111"
            ox, oy = float(ly["x"]) - pad, float(ly["y"]) - pad
            d.line([(a - ox, b - oy) for a, b in path_points(ly)], fill=_rgba(col, op), width=int(ly.get("strokeWidth", 4) or 4), joint="curve")
        elif t == "image":
            try:
                pic = _cubrir(ly, lw, lh, op)
                tile.alpha_composite(pic, (pad, pad))
            except Exception:                                                     # noqa: BLE001 — una imagen rota no tumba la exportación
                d.rectangle(box, outline=(200, 0, 0, 255), width=2)
        elif t == "text":
            col = _rgba(ly.get("color", "#111111"), op)
            yy = pad + ey
            for line in lines:
                tw = d.textlength(line, font=f)
                xx = pad + ex + {"left": 0, "center": (lw - tw) / 2, "right": lw - tw}[ly.get("align", "left")]
                d.text((xx, yy), line, font=f, fill=col)
                yy += size * 1.25
        if ly.get("rotation"):
            tile = tile.rotate(-float(ly["rotation"]), expand=True, resample=Image.BICUBIC)
        cx, cy = ly["x"] + ly["w"] / 2, ly["y"] + ly["h"] / 2
        img.alpha_composite(tile, (int(round(cx - tile.width / 2)), int(round(cy - tile.height / 2)))) if _inside(img, tile, cx, cy) \
            else _paste_clipped(img, tile, cx, cy)
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()


def _inside(img, tile, cx, cy) -> bool:
    x, y = int(round(cx - tile.width / 2)), int(round(cy - tile.height / 2))
    return x >= 0 and y >= 0 and x + tile.width <= img.width and y + tile.height <= img.height


def _paste_clipped(img, tile, cx, cy) -> None:
    """alpha_composite exige que la capa quepa: lo que se sale del artboard se recorta."""
    x, y = int(round(cx - tile.width / 2)), int(round(cy - tile.height / 2))
    sx, sy = max(0, -x), max(0, -y)
    ex, ey = min(tile.width, img.width - x), min(tile.height, img.height - y)
    if ex > sx and ey > sy:
        img.alpha_composite(tile.crop((sx, sy, ex, ey)), (x + sx, y + sy))


def paint_pdf(c, b: dict, k: float = 0.75) -> None:
    """Dibuja un lienzo en un canvas de reportlab con el origen abajo a la izquierda (página entera o figura dentro de un documento)."""
    from reportlab.lib.colors import Color, HexColor
    from reportlab.lib.utils import ImageReader

    from app.docspec.pipeline.render import pdf_draw, pdf_width
    w, h = int(b["width"]), int(b["height"])
    bg = b.get("background") or "#ffffff"
    if _color_ok(bg) and bg != "none":
        c.setFillColor(HexColor(bg))
        c.rect(0, 0, w * k, h * k, fill=1, stroke=0)
    for ly in primitives(b.get("layers")):
        x, y, lw, lh = float(ly["x"]) * k, float(ly["y"]) * k, float(ly["w"]) * k, float(ly["h"]) * k
        top = h * k - y                                                    # el origen de PDF está abajo a la izquierda
        c.saveState()
        if ly.get("rotation"):
            c.translate(x + lw / 2, top - lh / 2)
            c.rotate(-float(ly["rotation"]))
            c.translate(-(x + lw / 2), -(top - lh / 2))
        op = float(ly.get("opacity", 1))

        def col(v):
            cc = HexColor(v)
            return Color(cc.red, cc.green, cc.blue, alpha=op)
        fill = ly.get("fill", "#3b5bdb")
        stroke = ly.get("stroke", "none")
        if fill != "none":
            c.setFillColor(col(fill))
        if stroke != "none":
            c.setStrokeColor(col(stroke))
            c.setLineWidth(float(ly.get("strokeWidth", 1) or 1) * k)
        t = ly["type"]
        dofill, dostroke = int(fill != "none"), int(stroke != "none")
        if t == "rect":
            if ly.get("radius"):
                c.roundRect(x, top - lh, lw, lh, float(ly["radius"]) * k, fill=dofill, stroke=dostroke)
            else:
                c.rect(x, top - lh, lw, lh, fill=dofill, stroke=dostroke)
        elif t == "ellipse":
            c.ellipse(x, top - lh, x + lw, top, fill=dofill, stroke=dostroke)
        elif t == "line":
            lc = stroke if stroke != "none" else (fill if fill != "none" else "#111111")
            c.setStrokeColor(col(lc))
            c.setLineWidth(float(ly.get("strokeWidth", 4) or 4) * k)
            c.line(x, top, x + lw, top - lh)
        elif t == "path" and ly.get("closed"):
            p = c.beginPath()
            for i, (a, b_) in enumerate(path_points(ly)):
                (p.lineTo if i else p.moveTo)(a * k, h * k - b_ * k)
            p.close()
            c.drawPath(p, fill=dofill, stroke=dostroke)
        elif t == "path":
            lc = stroke if stroke != "none" else "#111111"
            c.setStrokeColor(col(lc))
            c.setLineWidth(float(ly.get("strokeWidth", 4) or 4) * k)
            pts = [(a * k, h * k - b * k) for a, b in path_points(ly)]
            c.lines([(*pts[i], *pts[i + 1]) for i in range(len(pts) - 1)])
        elif t == "image":
            try:
                if lw > 0 and lh > 0:                                          # recortada como en el lienzo (antes salía deformada y sin opacidad)
                    esc = min(2.0, 2400 / max(float(ly["w"]), float(ly["h"])))
                    pic = _cubrir(ly, max(1, round(float(ly["w"]) * esc)), max(1, round(float(ly["h"]) * esc)), op)
                    c.drawImage(ImageReader(pic), x, top - lh, lw, lh, mask="auto")
            except Exception:                                                 # noqa: BLE001
                pass
        elif t == "text":
            size = float(ly.get("fontSize", 48)) * k
            font = {"serif": "Times", "mono": "Courier"}.get(ly.get("font", "sans"), "Helvetica")
            font += "-Bold" if ly.get("fontWeight") == "bold" else ("" if font != "Times" else "-Roman")
            c.setFillColor(col(ly.get("color", "#111111")))
            yy = top - size
            for line in str(ly.get("text", "")).split("\n"):
                a = ly.get("align", "left")
                tw = pdf_width(line, font, size)
                pdf_draw(c, x + {"left": 0, "center": (lw - tw) / 2, "right": lw - tw}[a], yy, line, font, size)
                yy -= size * 1.25
        c.restoreState()


def _crop_marks(c, x: float, y: float, w: float, h: float, largo: float, hueco: float) -> None:
    c.saveState()
    c.setStrokeColorCMYK(1, 1, 1, 1)                                     # negro de registro: sale en todas las planchas
    c.setLineWidth(0.25)
    for cx, dx in ((x, -1), (x + w, 1)):
        for cy, dy in ((y, -1), (y + h, 1)):
            c.line(cx + dx * hueco, cy, cx + dx * (hueco + largo), cy)
            c.line(cx, cy + dy * hueco, cx, cy + dy * (hueco + largo))
    c.restoreState()


def render_pdf(boards: list[dict], *, bleed_mm: float = 0) -> bytes:
    """PDF con una página por artboard, del tamaño del artboard (1 px = 0,75 pt), dibujado desde las capas con reportlab. Con `bleed_mm` sale para
    imprenta: sangre, marcas de corte y las cajas de corte y sangrado declaradas. Lo que toca un borde se prolonga hasta la sangre."""
    from reportlab.pdfgen import canvas
    s = bleed_mm * 72 / 25.4
    margen = s + 18 if s else 0
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    for b in boards:
        w, h = int(b["width"]) * 0.75, int(b["height"]) * 0.75
        c.setPageSize((w + 2 * margen, h + 2 * margen))
        if s:
            c.setTrimBox((margen, margen, margen + w, margen + h))
            c.setBleedBox((margen - s, margen - s, margen + w + s, margen + h + s))
            _crop_marks(c, margen, margen, w, h, 12, s + 2)
            c.saveState()
            p = c.beginPath()
            p.rect(margen - s, margen - s, w + 2 * s, h + 2 * s)
            c.clipPath(p, stroke=0)
            c.translate(margen - s, margen - s)
            paint_pdf(c, _bled(b, s / 0.75))
            c.restoreState()
        else:
            paint_pdf(c, b)
        c.showPage()
    c.save()
    return buf.getvalue()


def _bled(b: dict, px: float) -> dict:
    """El artboard con `px` más por cada lado. Las formas y fotos sin girar que llegan a un borde crecen hasta la sangre; el resto no se mueve."""
    w, h = b["width"], b["height"]
    capas = []
    for ly in primitives(b.get("layers")):
        ly = {**ly, "x": ly["x"] + px, "y": ly["y"] + px}
        if ly["type"] in ("rect", "image") and not ly.get("rotation"):
            x0, y0, x1, y1 = ly["x"], ly["y"], ly["x"] + ly["w"], ly["y"] + ly["h"]
            x0, y0 = (0 if x0 <= px + 0.5 else x0), (0 if y0 <= px + 0.5 else y0)
            x1, y1 = (w + 2 * px if x1 >= w + px - 0.5 else x1), (h + 2 * px if y1 >= h + px - 0.5 else y1)
            ly = {**ly, "x": x0, "y": y0, "w": x1 - x0, "h": y1 - y0}
        capas.append(ly)
    return {**b, "width": w + 2 * px, "height": h + 2 * px, "layers": capas}
