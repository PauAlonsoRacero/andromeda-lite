"""excalidraw.py — pizarra ↔ `.excalidraw`, y la misma escena escondida dentro del PNG o del SVG para poder volver a abrirlos y seguir editando.

El formato es el de Excalidraw 0.18 (MIT), comprobado contra su código: flechas en ángulo recto (`elbowed`) atadas a sus notas con
`startBinding`/`endBinding`, textos dentro de su forma (`containerId`) y un marco por grupo. Lo que Excalidraw no sabe guardar (nota o forma,
color del grupo) viaja en `customData`, que respeta. También sale a D2, como texto. Lo que se lee de fuera es dato sin autoridad: se acota y se limpia."""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import math
import re
import zlib

from app.environments.color import hex6

MIME = "application/vnd.excalidraw+json"
MAX_ELEMENTS, MAX_JSON = 12_000, 20 * 1024 * 1024
FONT, LINE = 14, 18
_ID = re.compile(r"^[A-Za-z0-9_-]{1,24}$")
SHAPE = {"rect": "rectangle", "ellipse": "ellipse", "diamond": "diamond"}


class SceneError(ValueError):
    pass


def _seed(*x) -> int:
    return int(hashlib.sha256("/".join(map(str, x)).encode()).hexdigest()[:7], 16) + 1


def _element(id: str, kind: str, x, y, w, h, **kw) -> dict:
    return {"id": id, "type": kind, "x": x, "y": y, "width": w, "height": h, "angle": 0, "strokeColor": "#1e1e1e", "backgroundColor": "transparent", "fillStyle": "solid", "strokeWidth": 1,
            "strokeStyle": "solid", "roughness": 0, "opacity": 100, "groupIds": [], "frameId": None, "index": None, "roundness": None, "seed": _seed(id, kind), "version": 1,
            "versionNonce": _seed(kind, id), "isDeleted": False, "boundElements": [], "updated": 1, "link": None, "locked": False, **kw}


def _text(id: str, x, y, w, h, text: str, lines: list[str], *, size: int = FONT, align: str = "center", valign: str = "middle", color: str = "#1e1e1e", container: str | None = None, frame: str | None = None) -> dict:
    return _element(id, "text", x, y, w, h, strokeColor=color, frameId=frame, fontSize=size, fontFamily=2, text="\n".join(lines), originalText=text, textAlign=align, verticalAlign=valign,
                    containerId=container, autoResize=True, lineHeight=round(LINE / FONT, 4))


def build(c: dict, L: dict, *, ink=lambda fill: "#1e1e1e", fill=lambda n: n.get("color") or "#ffffff", line: str = "#495057", background: str = "#ffffff") -> dict:
    """Escena completa. `L` es la geometría ya calculada de la pizarra (texto ajustado, marcos): lo que se exporta es lo que se ve."""
    els: list[dict] = []

    def nuevo(e: dict) -> dict:
        els.append(e)
        return e
    marco = {g["id"]: f"frame-{g['id']}" for g in L["groups"]}
    colores = {g.get("id"): g.get("color") for g in c.get("groups", []) if isinstance(g, dict)}
    formas: dict[str, dict] = {}
    for n in L["nodes"]:
        fr = marco.get(n["group"])
        extra = {"customData": {"andromeda": {"kind": n["kind"], **({"shape": n["shape"]} if n["shape"] != "rect" or n["kind"] == "shape" else {}), **({} if n["color"] else {"plain": True})}}}
        if n["kind"] == "text":
            nuevo({**_text(n["id"], n["x"], n["y"], n["w"], n["h"], n["text"], n["lines"], align="left", valign="top", color=ink(background), frame=fr), **extra, "autoResize": False})
            formas[n["id"]] = els[-1]
            continue
        f = fill(n)
        forma = nuevo(_element(n["id"], SHAPE["rect" if n["kind"] == "note" else n["shape"]], n["x"], n["y"], n["w"], n["h"], backgroundColor=f, strokeColor=line, frameId=fr,
                               roundness={"type": 3} if n["kind"] == "note" or n["shape"] == "rect" else None, **extra))
        formas[n["id"]] = forma
        if n["text"]:
            alto = len(n["lines"]) * LINE
            nota = n["kind"] == "note"
            t = nuevo(_text(f"{n['id']}-t", n["x"] + 5, n["y"] + (5 if nota else (n["h"] - alto) / 2), n["w"] - 10, alto, n["text"], n["lines"], align="left" if nota else "center",
                            valign="top" if nota else "middle", color=ink(f), container=n["id"], frame=fr))
            forma["boundElements"].append({"type": "text", "id": t["id"]})
    for k, e in enumerate(L["edges"]):
        p = [[float(x), float(y)] for x, y in e["points"]]
        x0, y0 = p[0]
        rel = [[x - x0, y - y0] for x, y in p]
        eid = f"arrow-{e.get('id') or k}"
        recto = len(p) > 2 or p[0][0] == p[-1][0] or p[0][1] == p[-1][1]
        a, b = e["a"], e["b"]
        ata = lambda n, q: {"elementId": n["id"], "focus": 0, "gap": 1, "fixedPoint": [_frac(q[0], n["x"], n["w"]), _frac(q[1], n["y"], n["h"])] if recto else None}      # noqa: E731, B023
        misma = a["group"] and a["group"] == b["group"]
        flecha = nuevo(_element(eid, "arrow", x0, y0, max(x for x, _ in rel) - min(x for x, _ in rel), max(y for _, y in rel) - min(y for _, y in rel), strokeColor=line, strokeWidth=2,
                                frameId=marco.get(a["group"]) if misma else None, points=rel, lastCommittedPoint=None, startArrowhead=None, endArrowhead="arrow", elbowed=recto,
                                startBinding=ata(a, p[0]), endBinding=ata(b, p[-1]), **({"fixedSegments": None, "startIsSpecial": None, "endIsSpecial": None} if recto else {}),
                                customData={"andromeda": {"routed": bool(e.get("routed"))}}))
        for n in (a, b):
            formas[n["id"]]["boundElements"].append({"type": "arrow", "id": eid})
        if e["label"]:
            mx, my = middle(p)
            w = len(e["label"]) * 7
            t = nuevo(_text(f"{eid}-t", mx - w / 2, my - 8, w, 16, e["label"], [e["label"]], size=12, color=ink(background), container=eid))
            flecha["boundElements"].append({"type": "text", "id": t["id"]})
    for g in L["groups"]:
        nuevo(_element(marco[g["id"]], "frame", g["x"], g["y"], g["w"], g["h"], name=g["label"] or None, strokeColor="#bbbbbb", customData={"andromeda": {"color": colores.get(g["id"])}}))
    return {"type": "excalidraw", "version": 2, "source": "andromeda", "elements": els, "appState": {"gridSize": None, "viewBackgroundColor": background}, "files": {}}


def _frac(v: float, o: float, w: float) -> float:
    """Punto de anclaje 0..1. Excalidraw no admite 0,5 exacto (la dirección de salida queda sin definir)."""
    t = min(1.0, max(0.0, (v - o) / w if w else 0.5))
    return 0.5001 if abs(t - 0.5) < 1e-4 else round(t, 4)


def middle(p: list[list[float]]) -> tuple[float, float]:
    """Centro del tramo más largo: ahí va el rótulo del conector."""
    a, b = max(zip(p, p[1:], strict=False), key=lambda s: math.dist(*s))
    return (a[0] + b[0]) / 2, (a[1] + b[1]) / 2


# ── escena dentro de PNG y SVG (mismo formato que «Embed scene») ──
def _pack(scene: dict) -> str:
    txt = json.dumps(scene, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return json.dumps({"version": "1", "encoding": "bstring", "compressed": True, "encoded": zlib.compress(txt, 9).decode("latin-1")}, ensure_ascii=False)


def _unpack(raw: str) -> dict:
    try:
        d = json.loads(raw)
        if "encoded" not in d:
            return d
        datos = str(d["encoded"]).encode("latin-1")
        if d.get("compressed"):
            z = zlib.decompressobj()
            datos = z.decompress(datos, MAX_JSON)
            if z.unconsumed_tail:
                raise SceneError("la escena incrustada es demasiado grande")
        return json.loads(datos.decode("utf-8"))
    except (ValueError, zlib.error, TypeError, RecursionError) as exc:
        if isinstance(exc, SceneError):
            raise
        raise SceneError("la escena incrustada está dañada") from exc


def png_info(scene: dict):
    from PIL.PngImagePlugin import PngInfo
    i = PngInfo()
    i.add(b"tEXt", MIME.encode() + b"\0" + _pack(scene).encode("latin-1"))
    return i


def svg_metadata(scene: dict) -> str:
    return (f"<!-- svg-source:excalidraw --><metadata><!-- payload-type:{MIME} --><!-- payload-version:2 --><!-- payload-start -->"
            + base64.b64encode(_pack(scene).encode("latin-1")).decode() + "<!-- payload-end --></metadata>")


def read(data: bytes) -> dict:
    """Escena de un `.excalidraw`, o de un PNG o SVG que la lleve dentro. SceneError si no hay ninguna."""
    if len(data) > MAX_JSON:
        raise SceneError("el archivo es demasiado grande")
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        i = 8
        while i + 8 <= len(data):
            n, tipo = int.from_bytes(data[i:i + 4], "big"), data[i + 4:i + 8]
            cuerpo = data[i + 8:i + 8 + n]
            if tipo == b"tEXt" and cuerpo.startswith(MIME.encode() + b"\0"):
                return _check(_unpack(cuerpo.split(b"\0", 1)[1].decode("latin-1")))
            i += 12 + n
        raise SceneError("la imagen no lleva una pizarra dentro")
    try:
        txt = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise SceneError("no es una pizarra") from exc
    if (m := re.search(r"<!-- payload-start -->\s*([A-Za-z0-9+/=\s]+?)\s*<!-- payload-end -->", txt)) and f"payload-type:{MIME}" in txt:
        try:
            crudo = base64.b64decode(m.group(1))
        except (binascii.Error, ValueError) as exc:
            raise SceneError("la escena incrustada está dañada") from exc
        v = re.search(r"<!-- payload-version:(\d+) -->", txt)
        return _check(_unpack(crudo.decode("latin-1" if v and v.group(1) != "1" else "utf-8", "replace")))
    if txt.lstrip()[:1] == "<":
        raise SceneError("la imagen no lleva una pizarra dentro")
    try:
        return _check(json.loads(txt))
    except (ValueError, RecursionError) as exc:
        if isinstance(exc, SceneError):
            raise
        raise SceneError("no es un archivo de Excalidraw") from exc


def _check(d) -> dict:
    if not isinstance(d, dict) or not isinstance(d.get("elements"), list):
        raise SceneError("no es un archivo de Excalidraw")
    if len(d["elements"]) > MAX_ELEMENTS:
        raise SceneError(f"la pizarra tiene más de {MAX_ELEMENTS} elementos")
    return d


def _num(v, lo: float, hi: float, d: float = 0) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        return d
    v = min(hi, max(lo, v))
    return int(v) if v == int(v) else round(v, 2)


def to_board(scene: dict) -> tuple[dict, dict[str, int]]:
    """Escena → {nodes, edges, groups} y lo que no tiene equivalente: {tipo: cuántos}."""
    els = [e for e in scene["elements"] if isinstance(e, dict) and not e.get("isDeleted") and isinstance(e.get("id"), str)]
    por = {e["id"]: e for e in els}
    ids: dict[str, str] = {}
    usados = {e["id"] for e in els if _ID.match(e["id"])}

    def corto(i: str, pre: str) -> str:
        i0 = i.removeprefix("frame-").removeprefix("arrow-") if pre != "n" else i
        if i not in ids:
            if _ID.match(i0):
                ids[i] = i0
            else:
                k = 1
                while f"{pre}{k}" in usados:
                    k += 1
                usados.add(f"{pre}{k}")
                ids[i] = f"{pre}{k}"
        return ids[i]
    dentro: dict[str, str] = {}
    for e in els:
        if e.get("type") == "text" and isinstance(e.get("containerId"), str) and e["containerId"] in por:
            dentro[e["containerId"]] = str(e.get("originalText") or e.get("text") or "")[:2000]
    marca = lambda e: (e.get("customData") or {}).get("andromeda") or {} if isinstance(e.get("customData"), dict) else {}      # noqa: E731
    fuera: dict[str, int] = {}
    groups, nodes, edges = [], [], []
    for e in els:
        if e.get("type") in ("frame", "magicframe"):
            m = marca(e) if isinstance(marca(e), dict) else {}
            groups.append({"id": corto(e["id"], "g"), "label": str(e.get("name") or "")[:80], **({"color": hex6(m.get("color"))} if hex6(m.get("color")) else {})})
    marcos = {i for i, e in por.items() if e.get("type") in ("frame", "magicframe")}
    for e in els:
        t = e.get("type")
        m = marca(e) if isinstance(marca(e), dict) else {}
        if t in ("rectangle", "diamond", "ellipse") or (t == "text" and e["id"] not in {x["id"] for x in els if x.get("containerId") in por and x.get("type") == "text"}):
            forma = {v: k for k, v in SHAPE.items()}.get(t)
            kind = m.get("kind") if m.get("kind") in ("note", "shape", "text") else "text" if t == "text" else "shape" if t != "rectangle" else "note"
            color = None if m.get("plain") else hex6(e.get("backgroundColor"))
            n = {"id": corto(e["id"], "n"), "kind": kind, **({"shape": m.get("shape") if m.get("shape") in SHAPE else forma} if kind == "shape" else {}),
                 "text": str(e.get("originalText") or e.get("text") or "")[:2000] if t == "text" else dentro.get(e["id"], ""), "x": _num(e.get("x"), -100000, 100000), "y": _num(e.get("y"), -100000, 100000),
                 "w": _num(e.get("width"), 10, 5000, 100), "h": _num(e.get("height"), 10, 5000, 40), **({"color": color} if color else {})}
            if e.get("frameId") in marcos:
                n["group"] = corto(e["frameId"], "g")
            nodes.append(n)
    vivos = {n["id"] for n in nodes}
    for e in els:
        t = e.get("type")
        if t in ("arrow", "line"):
            a, b = ((e.get(k) or {}).get("elementId") if isinstance(e.get(k), dict) else None for k in ("startBinding", "endBinding"))
            if a in por and b in por and ids.get(a) in vivos and ids.get(b) in vivos and a != b:
                x = {"id": corto(e["id"], "e"), "from": ids[a], "to": ids[b], "label": dentro.get(e["id"], "")[:80]}
                p, m = e.get("points"), marca(e)
                if isinstance(p, list) and 2 <= len(p) <= 60 and (len(p) > 2 or (isinstance(m, dict) and m.get("routed"))) and all(isinstance(q, (list, tuple)) and len(q) >= 2 for q in p):
                    ox, oy = _num(e.get("x"), -100000, 100000), _num(e.get("y"), -100000, 100000)
                    x["points"] = [[_num(ox + _num(q[0], -1e5, 1e5), -1e5, 1e5), _num(oy + _num(q[1], -1e5, 1e5), -1e5, 1e5)] for q in p]
                edges.append(x)
            else:
                fuera["suelto"] = fuera.get("suelto", 0) + 1
        elif t not in ("rectangle", "diamond", "ellipse", "text", "frame", "magicframe"):
            k = str(t)[:20] if t in ("image", "freedraw", "embeddable", "iframe") else "otro"
            fuera[k] = fuera.get(k, 0) + 1
    return {"nodes": nodes, "edges": edges, "groups": groups}, fuera


# ── D2 ──
def _q(t: str) -> str:
    return '"' + str(t).replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$").replace("\r", "").replace("\n", "\\n") + '"'


def to_d2(c: dict, *, direction: str = "right", fill=lambda n: n.get("color") or "#ffffff") -> str:
    """Texto D2 (d2lang.com): grupos como contenedores, formas y rótulos. La colocación la decide quien lo dibuje."""
    out = [f"direction: {direction}", ""]
    gs = [g for g in c.get("groups", []) if isinstance(g, dict) and any(n.get("group") == g.get("id") for n in c["nodes"])]
    ruta = {n["id"]: (_q(n["group"]) + "." if n.get("group") in {g["id"] for g in gs} else "") + _q(n["id"]) for n in c["nodes"]}

    def nodo(n: dict, sangria: str) -> list[str]:
        forma = "text" if n.get("kind") == "text" else {"diamond": "diamond", "ellipse": "oval"}.get(n.get("shape", ""), "rectangle") if n.get("kind") == "shape" else "page"
        ln = [f"{sangria}{_q(n['id'])}: {_q(n.get('text', ''))} {{", f"{sangria}  shape: {forma}"]
        if forma != "text":
            ln.append(f'{sangria}  style.fill: "{fill(n)}"')
        return [*ln, sangria + "}"]
    for g in gs:
        out += [f"{_q(g['id'])}: {_q(g.get('label') or g['id'])} {{"] + [x for n in c["nodes"] if n.get("group") == g["id"] for x in nodo(n, "  ")] + ["}"]
    hechos = {g["id"] for g in gs}
    out += [x for n in c["nodes"] if n.get("group") not in hechos for x in nodo(n, "")] + [""]
    out += [f"{ruta[e['from']]} -> {ruta[e['to']]}" + (f": {_q(e['label'])}" if e.get("label") else "") for e in c["edges"] if e.get("from") in ruta and e.get("to") in ruta]
    return "\n".join(out).rstrip() + "\n"
