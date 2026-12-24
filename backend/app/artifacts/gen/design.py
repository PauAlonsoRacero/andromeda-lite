"""design.py — diseños. El modelo elige formato, composición, paleta y textos; el servidor maqueta las capas midiendo la tipografía, así que
nada se sale ni se pisa. Los cambios se piden sobre capas numeradas."""
from __future__ import annotations

import copy
import re

from app.artifacts.gen.base import S, Built, GenError, Job, Prompt, Retry, arr, integer, items, obj, parse_json, plain
from app.artifacts.gen.text import contrast
from app.environments.layers import fit

FORMATS = {"cuadrado": (1080, 1080), "historia": (1080, 1920), "cartel": (794, 1123), "horizontal": (1920, 1080), "banner": (1500, 500), "tarjeta": (1050, 600),
           "movil": (390, 844)}
#            fondo      tinta      acento     suave (superficie sobre el fondo)
PALETTES = {
    "pizarra": ("#1f2a3d", "#f5f1ea", "#e0a37a", "#2d3b54"), "papel": ("#f6f1e7", "#23201c", "#b4552d", "#e9dfcd"),
    "bosque": ("#17352b", "#f3efe2", "#d9b65a", "#24493c"), "oceano": ("#e9f1f6", "#12304a", "#1f6f9c", "#cfe1ec"),
    "ciruela": ("#3a2140", "#f8ecef", "#f09a7b", "#4f3056"), "coral": ("#fbe4db", "#40201c", "#cf4a35", "#f5cbbb"),
    "blanco": ("#ffffff", "#17181c", "#3b5bdb", "#edf0fb"), "noche": ("#121317", "#f2f2f0", "#8fb7ff", "#22252d"),
    "sol": ("#f9c846", "#2b2205", "#c43d1c", "#fbdb85"), "menta": ("#dff3ea", "#123b33", "#157a63", "#c2e6d8")}
LAYOUTS = ["titular", "centrado", "evento", "lista", "dato", "cita"]
_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
_PIEZA = obj({"layout": S(enum=LAYOUTS), "eyebrow": S(), "title": S(), "subtitle": S(), "details": arr(S(), 0, 6), "cta": S(), "footer": S()})
_CAPA = {"text": S(), "x": {"type": "number"}, "y": {"type": "number"}, "w": {"type": "number"}, "h": {"type": "number"}, "fill": S(), "color": S(),
         "fontSize": {"type": "number"}, "bold": {"type": "boolean"}, "align": S(enum=["left", "center", "right"]), "radius": {"type": "number"},
         "opacity": {"type": "number"}, "rotation": {"type": "number"}}


def prompt(job: Job) -> Prompt:
    if job.mode == "create":
        fijo = job.extra.get("size")
        return Prompt("Crea el diseño que se pide. Tú decides los textos y la composición; la maquetación se hace sola.\nDevuelve JSON:\n"
                      + (f"- `format`: se ignora, el lienzo ya mide {fijo[0]}×{fijo[1]}.\n" if fijo else "- `format`: cuadrado (publicación), historia (vertical), cartel (A4), horizontal (pantalla), banner, tarjeta o movil.\n")
                      + "- `palette`: " + ", ".join(PALETTES) + ". Elige la que pegue con el tema. `accent`: color #rrggbb solo si se pide un color concreto; si no, vacío.\n"
                      "- `font`: sans o serif.\n"
                      "- `pieces`: una por lienzo (varias solo si se piden varias). `layout`: titular (mensaje grande), centrado (anuncio elegante), evento (fecha, hora y lugar), "
                      "lista (puntos o pasos), dato (una cifra enorme en `title`) o cita (la frase en `title`, el autor en `subtitle`). "
                      "`title` menos de 60 caracteres; `subtitle` una frase corta; `eyebrow` 1 a 4 palabras encima del título; `details` los datos o puntos (cortos); "
                      "`cta` llamada a la acción de 1 a 4 palabras; `footer` web, usuario o nota. Deja vacío lo que no aporte. No repitas textos. Sin Markdown ni emojis.", 2500,
                      obj({"title": S(), "format": S(enum=list(FORMATS)), "palette": S(enum=list(PALETTES)), "accent": S(), "font": S(enum=["sans", "serif"]),
                           "pieces": arr(_PIEZA, 1, 8)}))
    lineas, k = [], 0
    for b in job.content["artboards"]:
        lineas.append(f"Lienzo «{b['name']}» ({b['id']}), {b['width']}×{b['height']}, fondo {b.get('background', '#ffffff')}")
        for ly in b.get("layers") or []:
            k += 1
            campos = {x: (round(v) if isinstance(v, float) else v) for x, v in ly.items() if x in ("x", "y", "w", "h", "text", "fill", "color", "fontSize", "fontWeight", "align", "radius", "stroke")}
            lineas.append(f"[{k}] {ly['type']} «{ly.get('name', '')}» {campos}")
    datos = "\n".join(lineas)
    if not k:
        raise GenError("no_layers")
    if len(datos) > job.limit:
        raise GenError("too_big")
    return Prompt("Modifica el diseño como se pide. Las capas van numeradas con [n] (de atrás a delante); x, y, w y h en píxeles del lienzo.\nDevuelve JSON con: "
                  "`update` (lista de {n, …} solo con lo que cambia en esa capa: text, x, y, w, h, fill, color, fontSize, bold, align, radius, opacity, rotation; `fill` para formas y `color` para textos), "
                  "`add` (capas nuevas: type text, rect, ellipse o line, con x, y, w, h y su texto o color; `artboard`: id del lienzo), `remove` (números de capa), `remove_artboards` (ids de lienzos que se quitan enteros) y "
                  "`background` (#rrggbb o vacío). Colores #rrggbb con buen contraste. No saques nada del lienzo ni pongas un texto encima de otro.", 3000,
                  obj({"update": arr(obj({"n": {"type": "integer"}, **_CAPA}, ["n"]), 0, 60),
                       "add": arr(obj({"type": S(enum=["text", "rect", "ellipse", "line"]), "artboard": S(), **_CAPA}, ["type", "x", "y", "w", "h"]), 0, 20),
                       "remove": arr({"type": "integer"}, 0, 60), "remove_artboards": arr(S(), 0, 20), "background": S()}, ["update", "add", "remove", "background"]), datos)


# ── maquetación ──
class _Lienzo:
    def __init__(self, w: int, h: int, pal: tuple, font: str):
        self.w, self.h, self.font, self.capas = w, h, font, []
        self.bg, self.ink, self.acc, self.soft = pal
        self.u = min(w, h) / 100
        self.m = round(self.u * 8)

    def forma(self, tipo: str, name: str, x, y, w, h, fill: str, **kw) -> None:
        self.capas.append({"id": f"c{len(self.capas) + 1}", "type": tipo, "name": name, "x": round(x), "y": round(y), "w": max(1, round(w)), "h": max(1, round(h)), "fill": fill, **kw})

    def texto(self, name: str, t: str, x, y, w, h, tam: int, color: str, bold: bool = False, align: str = "left", font: str = "") -> None:
        self.capas.append({"id": f"c{len(self.capas) + 1}", "type": "text", "name": name, "x": round(x), "y": round(y), "w": round(w), "h": max(1, round(h)), "text": t, "fontSize": tam,
                           "color": color, "fontWeight": "bold" if bold else "normal", "align": align, "font": font or self.font})

    def boton(self, t: str, x, y, tam: int, align: str = "left") -> int:
        from app.artifacts.kinds.design_layers import _font
        w = min(self.w - 2 * self.m, _font(tam, True, "sans", t).getlength(t) * 1.12 + tam * 2.4)
        h = tam * 2.3
        x = x - w / 2 if align == "center" else x
        self.forma("rect", "Botón", x, y, w, h, self.acc, radius=round(h / 2))
        self.texto("Texto del botón", t, x, y + h / 2 - tam * .64, w, tam * 1.25, tam, max((self.bg, self.ink, "#ffffff", "#111111"), key=lambda c: contrast(c, self.acc)), True, "center", "sans")
        return round(h)


def _pieza(p: dict, L: _Lienzo) -> None:
    t = {k: plain(p.get(k), n) for k, n in (("eyebrow", 40), ("title", 140), ("subtitle", 180), ("cta", 32), ("footer", 70))}
    puntos = [x for x in (plain(d, 90) for d in (p.get("details") or [])) if x][:6]
    lay, u, m, W, H = p.get("layout"), L.u, L.m, L.w, L.h
    ancho_total, vertical, bajo = W - 2 * m, H > W * 1.2, H < W * .62
    centrado = lay in ("centrado", "cita")
    # Decoración: una por composición, siempre detrás y en los bordes, nunca bajo el texto.
    if lay == "titular":
        r = (H * .95 if W > H * 1.2 else W * .62)
        L.forma("ellipse", "Círculo", W - r * .55, H - r * .6 if vertical else -r * .35, r, r, L.soft)
        L.forma("ellipse", "Acento", W - m - u * 9, m, u * 9, u * 9, L.acc)
    elif lay == "centrado":
        L.forma("rect", "Marco", m * .5, m * .5, W - m, H - m, "none", stroke=L.acc, strokeWidth=max(2, round(u * .35)), radius=round(u * 2))
    elif lay == "evento":
        L.forma("rect", "Banda", 0, 0, max(6, u * 2.2), H, L.acc)
    elif lay == "dato":
        L.forma("rect", "Franja", 0, H - u * 3, W, u * 3, L.acc)
    elif lay == "cita":
        L.texto("Comillas", "“", m, m * .6, ancho_total, u * 20, round(u * 22), L.acc, True, "center", "serif")
    else:
        L.forma("rect", "Línea", m, m, u * 12, max(4, u), L.acc)
    pie = u * 7 if t["footer"] else 0
    arriba = m + (u * 19 if lay == "cita" else u * 5 if lay == "lista" else 0)
    util = H - arriba - m - pie
    al, x, ancho = ("center", m, ancho_total) if centrado else ("left", m + (u * 2 if lay == "evento" else 0), ancho_total - (u * 2 if lay == "evento" else 0))
    if lay == "titular" and W > H * 1.2:
        ancho *= .72
    cx = W / 2 if centrado else x
    bloques: list[tuple] = []                       # (alto, separación después, función que pinta en y)

    def add(name, txt, frac, grande, chico, color, bold, lineas, sep, font=""):
        if not txt:
            return
        s, tam, h = fit(txt, ancho, util * frac, grande, chico, bold=bold, font=font or L.font, lineas=lineas)
        bloques.append((h, sep, lambda y: L.texto(name, s, x, y, ancho, h, tam, color, bold, al, font)))
    acento = L.acc if contrast(L.acc, L.bg) >= 3 else L.ink
    add("Antetítulo", t["eyebrow"].upper() if lay != "cita" else "", .1, u * 3.4, u * 2.2, acento, True, 1, u * 2.5, "sans")
    if lay == "dato":
        add("Cifra", t["title"], .5, u * (40 if len(t["title"]) <= 5 else 28), u * 7, acento, True, 2, u * 2)
        add("Texto", t["subtitle"], .25, u * 6, u * 3, L.ink, False, 4, u * 4)
    else:
        grande = u * (11 if puntos or len(t["title"]) > 40 else 14) * (1.45 if bajo else 1.15 if vertical else 1)
        add("Título", t["title"], .34 if puntos else .5, min(grande, u * 9) if lay in ("cita", "lista") else grande, u * 4, L.ink, lay != "cita", 5, u * 3)
        add("Autor" if lay == "cita" else "Subtítulo", t["subtitle"], .2, u * (6 if bajo else 4.6), u * 2.8, acento if lay == "cita" else L.ink, False, 4, u * 4)
    if puntos:
        ocupado = sum(b[0] + b[1] for b in bloques) + (u * 12 if t["cta"] else 0)
        cols = 2 if (bajo or W > H * 1.5) and len(puntos) > 2 else 1
        filas = -(-len(puntos) // cols)
        cada = max(u * 5, min(u * (15 if vertical else 12), (util - ocupado) / filas - u * 1.5))
        cw = (ancho - (cols - 1) * u * 3) / cols
        tarjeta, sangria = lay in ("lista", "evento"), u * 9 if lay == "lista" else u * 3 if lay == "evento" else 0
        hechos = [fit(q, cw - sangria - (u * 3 if tarjeta else 0), cada * .8, u * 4.4, u * 2.2, lineas=3, bold=lay == "evento" and i == 0) for i, q in enumerate(puntos)]
        tam = min(f[1] for f in hechos)
        hechos = [fit(q, cw - sangria - (u * 3 if tarjeta else 0), cada, tam, tam, lineas=9, bold=lay == "evento" and i == 0) for i, q in enumerate(puntos)]
        alto_fila = max(max(f[2] for f in hechos) + (u * 4 if tarjeta else u), min(cada, u * 9 if tarjeta else 0))

        def pinta(y):
            for i, (s, _, h) in enumerate(hechos):
                px, py = x + (i % cols) * (cw + u * 3), y + (i // cols) * (alto_fila + u * 1.5)
                if tarjeta:
                    L.forma("rect", f"Tarjeta {i + 1}", px, py, cw, alto_fila, L.soft, radius=round(u * 1.8))
                if lay == "lista":
                    L.texto(f"Número {i + 1}", str(i + 1), px + u * 1.5, py + alto_fila / 2 - tam * .75, u * 6, tam * 1.5, round(tam * 1.15),
                            L.acc if contrast(L.acc, L.soft) >= 3 else L.ink, True, "center")
                L.texto(f"Punto {i + 1}", s, px + sangria, py + (alto_fila - h) / 2, cw - sangria - (u * 3 if tarjeta else 0), h, tam, L.ink, lay == "evento" and i == 0, al)
        bloques.append((filas * alto_fila + (filas - 1) * u * 1.5, u * 4, pinta))
    if t["cta"]:
        tam = round(u * (5 if bajo else 3.8))
        bloques.append((tam * 2.3, 0, lambda y: L.boton(t["cta"], cx, y, tam, al)))
    total = sum(b[0] for b in bloques) + sum(b[1] for b in bloques[:-1])
    if total > util:                                # apretar los huecos antes que salirse
        k = max(.25, 1 - (total - util) / max(1, sum(b[1] for b in bloques[:-1])))
        bloques = [(a, s * k, f) for a, s, f in bloques]
        total = sum(b[0] for b in bloques) + sum(b[1] for b in bloques[:-1])
    libre = max(0, util - total)
    y = arriba + libre * (.3 if lay == "cita" else .5 if centrado or lay in ("dato", "evento", "lista") else .78 if vertical or H >= W * .9 else .5)
    for alto, sep, pintar in bloques:
        pintar(y)
        y += alto + sep
    if t["footer"]:
        s, tam, h = fit(t["footer"], ancho, u * 5, u * 2.8, u * 1.8, lineas=1)
        L.texto("Pie", s, x, H - m - h, ancho, h, tam, L.ink, False, al)


def compose(d: dict, size: tuple[int, int] | None = None, usados: set[str] = frozenset()) -> list[dict]:
    from app.artifacts.kinds import design_layers as dl
    pal = PALETTES.get(d.get("palette"), PALETTES["pizarra"])
    acc = str(d.get("accent") or "").strip()
    if _HEX.match(acc) and contrast(acc, pal[0]) >= 1.6:
        pal = (pal[0], pal[1], acc.lower(), pal[3])
    out, ids = [], set(usados)
    for i, p in enumerate(items(d, "pieces")[:8], 1):
        if not plain(p.get("title"), 140):
            continue
        w, h = size or FORMATS.get(d.get("format"), FORMATS["cuadrado"])
        L = _Lienzo(w, h, pal, "serif" if d.get("font") == "serif" else "sans")
        _pieza(p, L)
        aid = next(f"a{k}" for k in range(1, 99) if f"a{k}" not in ids)
        ids.add(aid)
        b = {"id": aid, "name": plain(p.get("title"), 40) or f"Lienzo {i}", "kind": "svg", "width": w, "height": h, "background": pal[0], "layers": L.capas}
        b["source"] = dl.svg_from_board(b)
        out.append(b)
    return out


def _limpia(x: dict) -> dict:
    """Solo valores que admite una capa."""
    from app.artifacts.kinds.design_layers import _NUM
    out: dict = {}
    for k in ("x", "y", "w", "h", "fontSize", "radius", "opacity", "rotation"):
        v = x.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            lo, hi = _NUM[k]
            out[k] = round(max(lo, min(hi, v)), 2)
    for k in ("fill", "color"):
        if _HEX.match(str(x.get(k) or "")):
            out[k] = x[k].lower()
    if isinstance(x.get("text"), str) and x["text"].strip():
        out["text"] = x["text"].replace("\\n", "\n").strip()[:2000]
    if isinstance(x.get("bold"), bool):
        out["fontWeight"] = "bold" if x["bold"] else "normal"
    if x.get("align") in ("left", "center", "right"):
        out["align"] = x["align"]
    return out


def _encaja(ly: dict, b: dict) -> None:
    """El texto cambiado se vuelve a partir a su ancho y, si no cabe en el lienzo, baja de tamaño."""
    if ly["type"] != "text":
        return
    w = min(max(ly["w"], 20), b["width"] - max(0, ly["x"])) if ly["x"] < b["width"] else ly["w"]
    s, tam, h = fit(" ".join(ly.get("text", "").split()), w, max(ly.get("fontSize", 48) * 1.3, b["height"] - ly["y"]), ly.get("fontSize", 48), 8,
                    bold=ly.get("fontWeight") == "bold", font=ly.get("font", "sans"), lineas=12)
    ly.update(text=s, fontSize=tam, h=max(h, 1))


def build(job: Job, text: str, truncated: bool) -> Built:
    from app.artifacts.kinds import design_layers as dl
    d, c = parse_json(text), copy.deepcopy(job.content)
    if job.mode == "create":
        previos = c["artboards"] if job.extra.get("append") else []
        nuevos = compose(d, job.extra.get("size"), {b["id"] for b in previos})
        if not nuevos:
            raise Retry("El diseño no tiene texto. Devuelve al menos una pieza con `title`.")
        return Built({**c, "tokens": c.get("tokens") or {}, "artboards": [*previos, *nuevos][:20]}, title=plain(d.get("title"), 80), counts={"boards": len(nuevos)})
    capas = [(b, ly) for b in c["artboards"] for ly in b.get("layers") or []]
    tocadas, tableros = 0, set()
    for x in items(d, "update"):
        n = integer(x.get("n"))
        if not n or n > len(capas):
            raise Retry(f"No existe la capa {x.get('n')}: hay {len(capas)}.")
        b, ly = capas[n - 1]
        cambio, antes = _limpia(x), dict(ly)
        if ly["type"] == "text":
            cambio.setdefault("color", cambio.pop("fill", ly.get("color", "#111111")))
            cambio.pop("fill", None)
        else:
            if "color" in cambio:
                cambio.setdefault("fill", cambio["color"])
            for k in ("color", "text", "fontSize", "fontWeight", "align"):
                cambio.pop(k, None)
        ly.update(cambio)
        if ly != antes and {"text", "fontSize", "w", "fontWeight"} & {k for k in cambio if cambio[k] != antes.get(k)}:
            _encaja(ly, b)
        tocadas += ly != antes
        tableros.add(b["id"])
    lienzos = {x for x in d.get("remove_artboards") or [] if isinstance(x, str)} & {b["id"] for b in c["artboards"]}
    if lienzos and len(lienzos) < len(c["artboards"]):
        c["artboards"] = [b for b in c["artboards"] if b["id"] not in lienzos]
        tocadas += len(lienzos)
    fuera = {id(capas[k - 1][1]) for k in map(integer, d.get("remove") or []) if k and k <= len(capas)}
    for b in c["artboards"]:
        if "layers" in b and any(id(ly) in fuera for ly in b["layers"]):
            b["layers"] = [ly for ly in b["layers"] if id(ly) not in fuera]
            tableros.add(b["id"])
    tocadas += len(fuera)
    con = [b for b in c["artboards"] if "layers" in b]
    for x in items(d, "add"):
        b = next((b for b in con if b["id"] == x.get("artboard")), con[0])
        ids = {ly["id"] for ly in b["layers"]}
        ly = {"id": next(f"c{k}" for k in range(1, 999) if f"c{k}" not in ids), "type": x["type"] if x.get("type") in ("text", "rect", "ellipse", "line") else "rect", "x": 0, "y": 0, "w": 200, "h": 80, **_limpia(x)}
        if ly["type"] == "text":
            if not ly.get("text"):
                continue
            ly["color"] = ly.get("color") or ly.get("fill") or "#111111"
            ly.pop("fill", None)
            ly.setdefault("fontSize", round(min(b["width"], b["height"]) * .045))
            _encaja(ly, b)
        else:
            ly["fill"] = ly.get("fill") or ly.get("color") or "#3b5bdb"
            for k in ("color", "text", "fontSize", "fontWeight", "align"):
                ly.pop(k, None)
            if ly["type"] == "line":
                ly["stroke"] = ly.pop("fill")
        b["layers"].append(ly)
        tableros.add(b["id"])
        tocadas += 1
    if _HEX.match(str(d.get("background") or "")):
        for b in con:
            if b.get("background", "#ffffff").lower() != d["background"].lower() and (len(con) == 1 or not tableros or b["id"] in tableros):
                b["background"] = d["background"].lower()
                tableros.add(b["id"])
                tocadas += 1
    if not tocadas:
        raise Retry("No has cambiado ninguna capa. Aplica lo que se pide.")
    for b in con:
        if b["id"] in tableros:
            b["source"] = dl.svg_from_board(b)
    return Built(c, counts={"layers": tocadas})
