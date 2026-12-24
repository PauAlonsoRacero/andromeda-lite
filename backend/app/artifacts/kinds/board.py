"""board.py — ART-06: pizarra con notas, formas, conectores y grupos. Lienzo propio (ADR docs/dev/adr-art06-pizarra.md). Nada sale de la máquina.
El agente organiza ideas con la operación `flow` (lista de textos → nodos conectados en cadena)."""
from __future__ import annotations

import io
import re
from html import escape
from pathlib import Path

from app.artifacts.kinds import ExportError, Kind, register, safe_name
from app.environments import board_layout, excalidraw
from app.environments import design_system as D
from app.environments.color import contrast, mix, readable_on

MAX_NODES, MAX_EDGES = 2000, 4000
NODE_KINDS = ("note", "shape", "text")
_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")
_ID = re.compile(r"^[A-Za-z0-9_-]{1,24}$")


def flow_nodes(items: list[str], direction: str = "right", start: int = 1, x0: int = 40, y0: int = 40) -> tuple[list[dict], list[dict]]:
    nodes, edges = [], []
    for n, text in enumerate(items):
        nid = f"n{start + n}"
        x, y = (x0 + n * 220, y0) if direction == "right" else (x0, y0 + n * 120)
        nodes.append({"id": nid, "kind": "note", "text": str(text)[:300], "x": x, "y": y, "w": 180, "h": 80, "color": "#fff3bf"})
        if n:
            edges.append({"id": f"e{start + n}", "from": f"n{start + n - 1}", "to": nid, "label": ""})
    return nodes, edges


# ── ART2-032: exportación fiel (texto completo con ajuste, grupos, formas, flechas) ───────────────────────────────────────────────
FONT = 14
LINE = 18
PAD = 10
MAX_PX = 8000
SHAPES = ("rect", "ellipse", "diamond")


def _font(size: int = FONT):
    from app.artifacts.kinds import design_layers as dl
    return dl._font(size, False)


def _wrap(text: str, width: float) -> list[str]:
    """Ajuste por palabras con la MISMA fuente en SVG y PNG; una palabra más ancha que la caja se parte (nada se recorta)."""
    f = _font()
    lim = max(20.0, width * 0.92)
    wid = lambda t: f.getlength(t) if hasattr(f, "getlength") else len(t) * FONT * 0.6      # noqa: E731
    out: list[str] = []
    for para in str(text).split("\n"):
        cur = ""
        for word in para.split(" "):
            cand = word if not cur else cur + " " + word
            if wid(cand) <= lim:
                cur = cand
                continue
            if cur:
                out.append(cur)
                cur = ""
            while len(word) > 1 and wid(word) > lim:
                k = len(word)
                while k > 1 and wid(word[:k]) > lim:
                    k -= 1
                out.append(word[:k])
                word = word[k:]
            cur = word
        out.append(cur)
    return out


def layout(c: dict) -> dict:
    """Geometría compartida por SVG y PNG: nodos con su texto ajustado (la caja crece si hace falta), grupos, conectores y límites."""
    nodes = []
    grown = 0
    for n in c["nodes"]:
        kind, shape = n.get("kind", "note"), n.get("shape")
        shape = shape if shape in SHAPES else "rect"
        lines = _wrap(n.get("text", ""), n["w"] - 2 * PAD) if n.get("text") else []
        need = len(lines) * LINE + 2 * PAD
        h = max(n["h"], need)
        grown += h > n["h"]
        nodes.append({"id": n["id"], "kind": kind, "shape": shape, "x": n["x"], "y": n["y"], "w": n["w"], "h": h, "lines": lines, "text": n.get("text", ""),
                      "color": n.get("color"), "group": n.get("group")})
    by = {n["id"]: n for n in nodes}
    groups, empty = [], []
    for g in c.get("groups", []):
        if not isinstance(g, dict):
            continue
        mem = [n for n in nodes if n["group"] == g.get("id")]
        if not mem:
            empty.append(str(g.get("id", "?")))
            continue
        x0, y0 = min(n["x"] for n in mem) - 16, min(n["y"] for n in mem) - 16 - LINE
        x1, y1 = max(n["x"] + n["w"] for n in mem) + 16, max(n["y"] + n["h"] for n in mem) + 16
        groups.append({"id": g.get("id"), "label": str(g.get("label") or g.get("name") or ""), "x": x0, "y": y0, "w": x1 - x0, "h": y1 - y0, "color": g.get("color")})
    edges = []
    for e in c["edges"]:
        if e.get("from") in by and e.get("to") in by:
            a, b = by[e["from"]], by[e["to"]]
            p = board_layout.path_of(e, a, b)
            x1, y1, x2, y2 = _edge_pts(a, b)
            edges.append({"id": e.get("id", ""), "a": a, "b": b, "label": str(e.get("label", "")), "routed": bool(p), "points": p or [[x1, y1], [x2, y2]]})
    px, py = [q[0] for e in edges for q in e["points"]], [q[1] for e in edges for q in e["points"]]
    xs0 = [n["x"] for n in nodes] + [g["x"] for g in groups] + px
    ys0 = [n["y"] for n in nodes] + [g["y"] for g in groups] + py
    xs1 = [n["x"] + n["w"] for n in nodes] + [g["x"] + g["w"] for g in groups] + px
    ys1 = [n["y"] + n["h"] for n in nodes] + [g["y"] + g["h"] for g in groups] + py
    mx, my = (min(0, min(xs0) - 20) if xs0 else 0), (min(0, min(ys0) - 20) if ys0 else 0)       # origen 0 salvo coordenadas negativas
    w, h = (max(xs1) + 40 - mx if xs1 else 240), (max(ys1) + 40 - my if ys1 else 140)
    return {"nodes": nodes, "groups": groups, "edges": edges, "x0": mx, "y0": my, "w": w, "h": h, "grown": grown, "empty_groups": empty}


def _edge_pts(a: dict, b: dict) -> tuple[float, float, float, float]:
    """Del centro de A al centro de B, recortado al borde de cada caja (rectángulo) para que la flecha se vea."""
    ax, ay, bx, by = a["x"] + a["w"] / 2, a["y"] + a["h"] / 2, b["x"] + b["w"] / 2, b["y"] + b["h"] / 2
    dx, dy = bx - ax, by - ay

    def clip(n, sx, sy, ddx, ddy):
        if ddx == 0 and ddy == 0:
            return sx, sy
        t = min((n["w"] / 2) / abs(ddx) if ddx else 1e9, (n["h"] / 2) / abs(ddy) if ddy else 1e9)
        return sx + ddx * t, sy + ddy * t
    x1, y1 = clip(a, ax, ay, dx, dy)
    x2, y2 = clip(b, bx, by, -dx, -dy)
    return x1, y1, x2, y2


def _arrow(x1: float, y1: float, x2: float, y2: float, size: float = 10.0) -> list[tuple[float, float]]:
    import math
    ang = math.atan2(y2 - y1, x2 - x1)
    return [(x2, y2), (x2 - size * math.cos(ang - 0.4), y2 - size * math.sin(ang - 0.4)), (x2 - size * math.cos(ang + 0.4), y2 - size * math.sin(ang + 0.4))]


class Skin:
    """Colores con los que se dibuja: los de siempre, los del estilo de la pizarra o los del modo oscuro."""

    def __init__(self, c: dict, dark: bool = False):
        st = D.from_content(c.get("theme"))
        dark = dark or bool(st and st.dark)
        self.dark = dark
        if st is not None and st.dark == dark:
            self.bg, self.line, self.ink0 = st.colors["background"], st.colors["muted"], st.colors["text"]
        else:
            self.bg, self.line, self.ink0 = ("#16181d", "#9aa3ad", "#e9ecef") if dark else ("#ffffff", "#495057", "#212529")
        self.frame = mix(self.bg, self.ink0, 0.06) if dark else "#f1f3f5"
        self.edge = mix(self.bg, self.ink0, 0.4) if dark else "#868e96"

    def fill(self, n: dict) -> str:
        f = n.get("color") or ("#fff3bf" if n["kind"] == "note" else "#e7f5ff")
        if self.dark and contrast(f, "#000000") > 6:                     # un pastel sobre negro deslumbra: se queda con el tono, no con la luz
            f = mix(self.bg, f, 0.24)
        return f

    def ink(self, fill: str) -> str:
        return self.ink0 if contrast(self.ink0, fill) >= 4.5 else readable_on(fill)


def _svg(c: dict, *, dark: bool = False, scene: dict | None = None) -> str:
    L, K = layout(c), Skin(c, dark)
    ox, oy = L["x0"], L["y0"]
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {L["w"]:.0f} {L["h"]:.0f}" width="{L["w"]:.0f}" height="{L["h"]:.0f}">'
             + (excalidraw.svg_metadata(scene) if scene else "") +
             '<defs><marker id="ah" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="8" markerHeight="8" orient="auto-start-reverse">'
             f'<path d="M0 0L10 5L0 10z" fill="{K.line}"/></marker></defs><rect width="100%" height="100%" fill="{K.bg}"/>']
    for g in L["groups"]:
        color = g["color"] if g["color"] and _COLOR.match(str(g["color"])) and not K.dark else K.frame
        parts.append(f'<rect x="{g["x"] - ox:.0f}" y="{g["y"] - oy:.0f}" width="{g["w"]:.0f}" height="{g["h"]:.0f}" rx="10" fill="{color}" '
                     f'fill-opacity="0.5" stroke="{K.edge}" stroke-dasharray="6 4"/>')
        if g["label"]:
            parts.append(f'<text x="{g["x"] - ox + 8:.0f}" y="{g["y"] - oy + 14:.0f}" font-size="12" font-family="sans-serif" fill="{K.line}">{escape(g["label"])}</text>')
    for e in L["edges"]:
        pts = " ".join(f"{x - ox:.0f},{y - oy:.0f}" for x, y in e["points"])
        parts.append(f'<polyline points="{pts}" fill="none" stroke="{K.line}" stroke-width="2" stroke-linejoin="round" marker-end="url(#ah)"/>')
    for n in L["nodes"]:
        x, y, w, h = n["x"] - ox, n["y"] - oy, n["w"], n["h"]
        libre = n["kind"] == "text" and not n["color"]
        stroke, fill = ("none", "none") if libre else (K.line, K.fill(n))
        if n["shape"] == "ellipse" and n["kind"] != "note":
            parts.append(f'<ellipse cx="{x + w / 2:.0f}" cy="{y + h / 2:.0f}" rx="{w / 2:.0f}" ry="{h / 2:.0f}" fill="{fill}" stroke="{stroke}"/>')
        elif n["shape"] == "diamond" and n["kind"] != "note":
            parts.append(f'<polygon points="{x + w / 2:.0f},{y:.0f} {x + w:.0f},{y + h / 2:.0f} {x + w / 2:.0f},{y + h:.0f} {x:.0f},{y + h / 2:.0f}" fill="{fill}" stroke="{stroke}"/>')
        else:
            parts.append(f'<rect x="{x:.0f}" y="{y:.0f}" width="{w:.0f}" height="{h:.0f}" rx="8" fill="{fill}" stroke="{stroke}"/>')
        centered = n["kind"] == "shape" or n["shape"] != "rect"
        top = y + PAD + (h - 2 * PAD - len(n["lines"]) * LINE) / 2 if centered else y + PAD
        for i, ln in enumerate(n["lines"]):
            tx = x + w / 2 if centered else x + PAD
            anchor = ' text-anchor="middle"' if centered else ""
            parts.append(f'<text x="{tx:.0f}" y="{top + (i + 1) * LINE - 5:.0f}" font-size="{FONT}" font-family="sans-serif" fill="{K.ink(K.bg if libre else fill)}"'
                         f'{anchor} xml:space="preserve">{escape(ln)}</text>')
    for e in L["edges"]:                                                 # los rótulos, encima de todo y con su fondo: la línea no los tacha
        if e["label"]:
            mx, my = excalidraw.middle(e["points"])
            w = _font(12).getlength(e["label"]) + 10 if hasattr(_font(12), "getlength") else len(e["label"]) * 7 + 10
            parts.append(f'<rect x="{mx - ox - w / 2:.0f}" y="{my - oy - 9:.0f}" width="{w:.0f}" height="18" rx="4" fill="{K.bg}"/>'
                         f'<text x="{mx - ox:.0f}" y="{my - oy + 4:.0f}" font-size="12" font-family="sans-serif" text-anchor="middle" fill="{K.ink0}">{escape(e["label"])}</text>')
    return "".join(parts) + "</svg>"


def _png(c: dict, *, scale: float = 1, dark: bool = False, scene: dict | None = None) -> tuple[bytes, dict]:
    from PIL import Image, ImageDraw
    L, K = layout(c), Skin(c, dark)
    sc = min(float(scale), MAX_PX / L["w"], MAX_PX / L["h"])
    S = lambda v: v * sc                                                                # noqa: E731
    w, h = max(1, int(L["w"] * sc)), max(1, int(L["h"] * sc))
    im = Image.new("RGB", (w, h), K.bg)
    d = ImageDraw.Draw(im)
    ox, oy = L["x0"], L["y0"]
    f = _font(max(6, int(FONT * sc)))
    f_small = _font(max(6, int(12 * sc)))
    fino, grueso = max(1, round(sc)), max(1, round(2 * sc))
    for g in L["groups"]:
        x0, y0, x1, y1 = S(g["x"] - ox), S(g["y"] - oy), S(g["x"] - ox + g["w"]), S(g["y"] - oy + g["h"])
        color = g["color"] if g["color"] and _COLOR.match(str(g["color"])) and not K.dark else None
        d.rounded_rectangle([x0, y0, x1, y1], radius=S(10), fill=mix(K.bg, color, 0.5) if color else K.frame, outline=K.edge, width=fino)
        if g["label"]:
            d.text((x0 + S(8), y0 + S(4)), g["label"], font=f_small, fill=K.line)
    for e in L["edges"]:
        p = [(S(x - ox), S(y - oy)) for x, y in e["points"]]
        d.line(p, fill=K.line, width=grueso, joint="curve")
        d.polygon(_arrow(*p[-2], *p[-1], size=max(10.0 * sc, 6)), fill=K.line)
    for n in L["nodes"]:
        x, y, ww, hh = S(n["x"] - ox), S(n["y"] - oy), S(n["w"]), S(n["h"])
        libre = n["kind"] == "text" and not n["color"]
        stroke, fill = (None, None) if libre else (K.line, K.fill(n))
        tinta = K.ink(K.bg if libre else fill)
        if n["shape"] == "ellipse" and n["kind"] != "note":
            d.ellipse([x, y, x + ww, y + hh], fill=fill, outline=stroke, width=fino)
        elif n["shape"] == "diamond" and n["kind"] != "note":
            d.polygon([(x + ww / 2, y), (x + ww, y + hh / 2), (x + ww / 2, y + hh), (x, y + hh / 2)], fill=fill, outline=stroke, width=fino)
        elif not libre:
            d.rounded_rectangle([x, y, x + ww, y + hh], radius=S(8), fill=fill, outline=stroke, width=fino)
        centered = n["kind"] == "shape" or n["shape"] != "rect"
        top = y + S(PAD) + (hh - S(2 * PAD) - S(len(n["lines"]) * LINE)) / 2 if centered else y + S(PAD)
        for i, ln in enumerate(n["lines"]):
            if centered:
                d.text((x + ww / 2, top + i * S(LINE)), ln, font=f, fill=tinta, anchor="ma")
            else:
                d.text((x + S(PAD), top + i * S(LINE)), ln, font=f, fill=tinta)
    for e in L["edges"]:
        if e["label"]:
            mx, my = excalidraw.middle(e["points"])
            mx, my = S(mx - ox), S(my - oy)
            tw = f_small.getlength(e["label"]) if hasattr(f_small, "getlength") else len(e["label"]) * 7 * sc
            d.rounded_rectangle([mx - tw / 2 - S(5), my - S(9), mx + tw / 2 + S(5), my + S(9)], radius=S(4), fill=K.bg)
            d.text((mx, my - S(7)), e["label"], font=f_small, fill=K.ink0, anchor="ma")
    buf = io.BytesIO()
    im.save(buf, "PNG", **({"pnginfo": excalidraw.png_info(scene)} if scene else {}))
    info = {"lines": {n["id"]: n["lines"] for n in L["nodes"]}, "scale": min(1.0, sc / scale), "grown": L["grown"], "empty_groups": L["empty_groups"]}
    return buf.getvalue(), info


def scene_of(c: dict, *, dark: bool = False) -> dict:
    K = Skin(c, dark)
    return excalidraw.build(c, layout(c), ink=K.ink, fill=K.fill, line=K.line, background=K.bg)


def layout_declared(L_info: dict) -> list[str]:
    out = []
    if L_info.get("grown"):
        out.append(f"{L_info['grown']} nodo(s) se dibujan más altos que en el lienzo para mostrar su texto completo")
    if L_info.get("empty_groups"):
        out.append("grupos sin nodos no dibujados: " + ", ".join(L_info["empty_groups"][:5]))
    if L_info.get("scale", 1) < 1:
        out.append(f"imagen reducida al {round(L_info['scale'] * 100)} % para no pasar de {MAX_PX} px")
    return out


def _edge_ids(edges: list[dict]) -> list[dict]:
    """Un conector sin id, o con uno repetido, recibe el siguiente libre: con ids repetidos, borrar o mover uno afectaba a los dos."""
    vistos = [str(e.get("id") or "") for e in edges]
    if len(set(vistos)) == len(vistos) and all(map(_ID.match, vistos)):
        return edges
    usados, ya, n, out = set(vistos), set(), 0, []
    for e, i in zip(edges, vistos, strict=True):
        if not _ID.match(i) or i in ya:
            n += 1
            while f"e{n}" in usados:
                n += 1
            i = f"e{n}"
            usados.add(i)
            e = {**e, "id": i}
        ya.add(i)
        out.append(e)
    return out


class Board(Kind):
    name, label, formats = "whiteboard", "Pizarra", ("json", "excalidraw", "d2", "svg", "svg-dark", "png", "png@2x", "png@3x", "png-dark", "png-dark@2x", "png-dark@3x", "html")
    format_notes = {"excalidraw": "se abre y se edita en Excalidraw", "d2": "texto D2: grupos, formas y conectores",
                    "png": "lleva la pizarra dentro: se puede volver a importar", "svg": "lleva la pizarra dentro: se puede volver a importar"}
    empty_template = "vacia"
    templates = {"vacia": {"nodes": [], "edges": [], "groups": []},
                 "flujo": {"nodes": flow_nodes(["Idea", "Plan", "Resultado"])[0], "edges": flow_nodes(["Idea", "Plan", "Resultado"])[1], "groups": []}}

    def validate(self, content) -> dict:
        if not isinstance(content, dict):
            raise ValueError("una pizarra es un objeto {nodes, edges, groups}")
        nodes, edges, groups = content.get("nodes", []), content.get("edges", []), content.get("groups", [])
        if not all(isinstance(x, list) for x in (nodes, edges, groups)):
            raise ValueError("«nodes», «edges» y «groups» deben ser listas")
        if len(nodes) > MAX_NODES or len(edges) > MAX_EDGES:
            raise ValueError(f"máximo {MAX_NODES} nodos y {MAX_EDGES} conectores")
        gids = {g.get("id") for g in groups if isinstance(g, dict)}
        ids = set()
        for n in nodes:
            if not isinstance(n, dict) or not _ID.match(str(n.get("id", ""))) or n["id"] in ids:
                raise ValueError("cada nodo necesita un «id» único")
            ids.add(n["id"])
            if n.get("kind") not in NODE_KINDS:
                raise ValueError(f"nodo {n['id']}: «kind» debe ser {', '.join(NODE_KINDS)}")
            for k in ("x", "y"):
                if not isinstance(n.get(k), (int, float)) or abs(n[k]) > 100000:
                    raise ValueError(f"nodo {n['id']}: «{k}» numérico")
            for k in ("w", "h"):
                if not isinstance(n.get(k), (int, float)) or not 10 <= n[k] <= 5000:
                    raise ValueError(f"nodo {n['id']}: «{k}» entre 10 y 5000")
            if not isinstance(n.get("text", ""), str) or len(n.get("text", "")) > 2000:
                raise ValueError(f"nodo {n['id']}: texto de hasta 2000 caracteres")
            if "color" in n and not _COLOR.match(str(n["color"])):
                raise ValueError(f"nodo {n['id']}: color #rrggbb")
            if n.get("group") and n["group"] not in gids:
                raise ValueError(f"nodo {n['id']}: grupo desconocido")
        for e in edges:
            if not isinstance(e, dict) or e.get("from") not in ids or e.get("to") not in ids:
                raise ValueError("un conector une dos nodos que existen")
            if "points" in e and not board_layout.valid_points(e["points"]):
                raise ValueError("conector: «points» es una lista de 2 a 60 pares [x, y]")
        out = {"nodes": nodes, "edges": _edge_ids(edges), "groups": groups}
        if content.get("theme") is not None:
            out["theme"] = D.check_content(content["theme"])
        return out

    def expand_ops(self, content, ops):
        """`flow {items:[...], direction}` añade nodos conectados en cadena; `connect {from,to}` añade un conector."""
        out = []
        y_free = 40 + max([n["y"] + n["h"] for n in content["nodes"]] + [0]) if content["nodes"] else 40
        n_next = 1 + max([int(re.sub(r"\D", "", n["id"]) or 0) for n in content["nodes"]] + [0])
        for o in ops:
            if isinstance(o, dict) and o.get("op") == "flow":
                items = o.get("items")
                if not isinstance(items, list) or not items or len(items) > 200:
                    raise ValueError("flow: «items» lista de 1 a 200 textos")
                nodes, edges = flow_nodes([str(i) for i in items], o.get("direction", "right"), n_next, 40, y_free)
                y_free = max(n["y"] + n["h"] for n in nodes) + 40            # el siguiente flujo del mismo parche empieza debajo
                n_next += len(nodes)
                out += [{"op": "add", "path": "/nodes/-", "value": n} for n in nodes] + [{"op": "add", "path": "/edges/-", "value": e} for e in edges]
            elif isinstance(o, dict) and o.get("op") == "connect":
                out.append({"op": "add", "path": "/edges/-", "value": {"id": f"e{len(content['edges']) + 1 + len(out)}", "from": o.get("from"), "to": o.get("to"), "label": str(o.get("label", ""))[:80]}})
            elif isinstance(o, dict) and o.get("op") == "arrange":
                # Recoloca todo sin solapes y traza los conectores. Vale lo que haya en la pizarra ANTES de este parche.
                import copy

                from app.artifacts.gen.board import arrange
                plano = o.get("layout") or ("flujo" if content["edges"] else "columnas")
                if plano not in ("flujo", "columnas", "mapa") or o.get("direction", "right") not in ("right", "down"):
                    raise ValueError("arrange: «layout» flujo, columnas o mapa, y «direction» right o down")
                c = copy.deepcopy({k: content.get(k, []) for k in ("nodes", "edges", "groups")})
                arrange(c, plano, down=o.get("direction") == "down")
                out += [{"op": "set", "path": "/nodes", "value": c["nodes"]}, {"op": "set", "path": "/edges", "value": c["edges"]}]
            else:
                out.append(o)
        return out

    def export(self, art: dict, fmt: str, directory: Path):
        self._check_fmt(fmt)
        from app.artifacts import export_fidelity
        from app.docspec.schema import xml_safe
        oscuro, escala = "-dark" in fmt, int(fmt[-2]) if fmt.endswith("x") else 1
        sufijo = ("-oscuro" if oscuro else "") + (f"-{escala}x" if escala > 1 else "")
        fmt = re.split(r"[-@]", fmt)[0]
        c, name = xml_safe(art["content"]), safe_name(art["title"] + sufijo, fmt)
        if fmt == "json":
            import json
            return json.dumps(c, ensure_ascii=False, indent=1).encode("utf-8"), "application/json", name
        L = layout(c)
        decl = layout_declared({"grown": L["grown"], "empty_groups": L["empty_groups"]})
        if fmt == "excalidraw":
            import json
            escena = scene_of(c)
            if len(excalidraw.to_board(escena)[0]["nodes"]) != len(c["nodes"]):
                raise ExportError("la pizarra de Excalidraw no tiene todas las notas")
            return json.dumps(escena, ensure_ascii=False, indent=1).encode("utf-8"), excalidraw.MIME, name
        if fmt == "d2":
            return excalidraw.to_d2(c, fill=Skin(c).fill).encode("utf-8"), "text/plain; charset=utf-8", name
        if fmt == "svg":
            from lxml import etree
            data = _svg(c, dark=oscuro, scene=scene_of(c)).encode("utf-8")
            etree.fromstring(data, etree.XMLParser(resolve_entities=False, no_network=True))
            export_fidelity.finish("whiteboard", c, "svg", data, declared=decl)
            return data, "image/svg+xml", name
        if fmt == "html":                                                          # ART2-019: autocontenido, sin scripts ni red
            from app.artifacts import artifact_package as _ap
            data = _ap.board_html(art["title"], _svg(c)).encode("utf-8")
            _ap.assert_self_contained(data)
            export_fidelity.finish("whiteboard", c, "html", data, declared=decl)
            return data, "text/html; charset=utf-8", name
        data, info = _png(c, scale=escala, dark=oscuro, scene=scene_of(c))
        from PIL import Image
        try:
            Image.open(io.BytesIO(data)).verify()
        except Exception as exc:                                                  # noqa: BLE001
            raise ExportError(f"el PNG generado no se pudo reabrir: {type(exc).__name__}") from exc
        # un PNG no se puede leer como texto: se comprueba que el texto que se DIBUJÓ (líneas ajustadas) es el del nodo, completo
        from app.artifacts import export_map
        for n in c["nodes"]:
            if export_map.norm("".join(info["lines"][n["id"]])) != export_map.norm(n.get("text", "")):
                raise ExportError(f"el texto del nodo {n['id']} no se dibujó completo")
        export_fidelity.finish("whiteboard", c, "png", data, declared=layout_declared(info), check_text=False)
        return data, "image/png", name


register(Board())
