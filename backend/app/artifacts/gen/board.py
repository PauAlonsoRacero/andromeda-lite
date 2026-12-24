"""board.py — pizarras. El modelo solo dice qué notas hay, a qué grupo van y cómo se conectan; la colocación la calcula el servidor."""
from __future__ import annotations

import copy
import re

from app.artifacts.gen.base import S, Built, GenError, Job, Prompt, Retry, arr, integer, items, obj, parse_json, plain
from app.environments import board_layout

_PASTEL = ["#fff3bf", "#d3e4fd", "#d8f0dc", "#fbdcd3", "#e6dcf7", "#d5f0ef", "#fde2ef", "#ebe6da"]
_COLOR = {"amarillo": 0, "azul": 1, "verde": 2, "rojo": 3, "morado": 4, "turquesa": 5, "rosa": 6, "gris": 7}
_W, _GX, _GY = 200, 90, 28
_TIPO = {"nota": ("note", None), "paso": ("shape", "rect"), "decision": ("shape", "diamond"), "inicio_fin": ("shape", "ellipse")}
_ENLACE = obj({"from": {"type": "integer"}, "to": {"type": "integer"}, "label": S()}, ["from", "to"])


def prompt(job: Job) -> Prompt:
    if job.mode == "create":
        return Prompt("Crea la pizarra que se pide.\nDevuelve JSON: `title`; `layout`: `flujo` (pasos conectados), `columnas` (notas agrupadas por temas) o `mapa` (idea central y ramas); "
                      "`groups`: nombres de los grupos o temas (vacío en un flujo simple); `notes`: lista de {id, text, group, type}, con id 1, 2, 3…, `group` el número del grupo (1 = el primero; 0 = ninguno) "
                      "y `type` nota, paso, decision o inicio_fin; `links`: lista de {from, to, label} entre ids.\n"
                      "Texto de cada nota: corto y concreto (menos de 90 caracteres), sin Markdown. En `mapa`, la nota 1 es la idea central y cada rama se conecta desde ella. "
                      "En `flujo`, todos los pasos van conectados y las decisiones etiquetan sus salidas (Sí / No). Entre 6 y 24 notas.", 4000,
                      obj({"title": S(), "layout": S(enum=["flujo", "columnas", "mapa"]), "groups": arr(S(), 0, 7),
                           "notes": arr(obj({"id": {"type": "integer"}, "text": S(), "group": {"type": "integer"}, "type": S(enum=list(_TIPO))}), 3, 40),
                           "links": arr(_ENLACE, 0, 60)}))
    c = job.content
    num = {n["id"]: i for i, n in enumerate(c["nodes"], 1)}
    grupos = {g.get("id"): g.get("label", "") for g in c.get("groups", [])}
    datos = "\n".join(f"[{i}] {n.get('text', '')!r}" + (f" · grupo {grupos.get(n.get('group'))!r}" if n.get("group") else "") for i, n in enumerate(c["nodes"], 1))
    datos += "\nConexiones: " + (", ".join(f"{num[e['from']]}→{num[e['to']]}" + (f" ({e['label']})" if e.get("label") else "") for e in c["edges"]) or "ninguna")
    if len(datos) > job.limit:
        raise GenError("too_big")
    return Prompt("Modifica la pizarra como se pide. Las notas van numeradas con [n].\nDevuelve JSON con las listas que hagan falta (vacías las demás): "
                  "`add` {id, text, group, near} (id nuevo a partir de 1001; `group`: nombre del grupo, existente o nuevo, o vacío; `near`: nota junto a la que va, 0 si da igual), "
                  "`update` {n, text, color, group} (color: " + ", ".join(_COLOR) + ", o vacío para no cambiarlo; `text` completo o vacío para no cambiarlo), "
                  "`remove` (números de nota), `ungroup` (nombres de grupos que se quitan sin borrar sus notas), `connect` {from, to, label} y `disconnect` {from, to}. "
                  "`arrange`: true solo si se pide ordenar, agrupar o recolocar.", 3500,
                  obj({"add": arr(obj({"id": {"type": "integer"}, "text": S(), "group": S(), "near": {"type": "integer"}}), 0, 40),
                       "update": arr(obj({"n": {"type": "integer"}, "text": S(), "color": S(), "group": S()}, ["n"]), 0, 60),
                       "remove": arr({"type": "integer"}, 0, 60), "ungroup": arr(S(), 0, 20), "connect": arr(_ENLACE, 0, 60),
                       "disconnect": arr(obj({"from": {"type": "integer"}, "to": {"type": "integer"}}), 0, 60), "arrange": {"type": "boolean"}},
                      ["add", "update", "remove", "connect", "arrange"]), datos)


def _alto(n: dict) -> int:
    from app.artifacts.kinds.board import LINE, PAD, _wrap
    h = len(_wrap(n["text"], n["w"] - 2 * PAD)) * LINE + 2 * PAD + 14
    if n.get("shape") in ("diamond", "ellipse"):
        h = int(h * 1.7) + 16
    return max(72, h)


def _columna(ns: list[dict], x: float, centro: float | None, y0: float = 0) -> None:
    alto = sum(n["h"] for n in ns) + _GY * (len(ns) - 1)
    y = centro - alto / 2 if centro is not None else y0
    for n in ns:
        n["x"], n["y"] = round(x), round(y)
        y += n["h"] + _GY


def arrange(c: dict, layout: str, x0: float = 60, y0: float = 60, *, down: bool = False) -> None:
    """Coloca todas las notas de `c` en el sitio."""
    nodes, edges = c["nodes"], c["edges"]
    if not nodes:
        return
    for n in nodes:
        n["w"] = _W + (40 if n.get("shape") == "diamond" else 0)
        n["h"] = _alto(n)
    if layout == "mapa" and len(nodes) > 2:
        centro, resto = nodes[0], nodes[1:]
        centro.update(w=240, h=max(96, _alto({**centro, "w": 240})))
        padre: dict[str, str] = {}
        vistos, cola = {centro["id"]}, [centro["id"]]
        while cola:
            i = cola.pop(0)
            for e in edges:
                for a, b in ((e["from"], e["to"]), (e["to"], e["from"])):
                    if a == i and b not in vistos:
                        vistos.add(b)
                        padre[b] = i
                        cola.append(b)
        for n in resto:
            padre.setdefault(n["id"], centro["id"])
        hijos: dict[str, list[dict]] = {}
        for n in resto:
            hijos.setdefault(padre[n["id"]], []).append(n)

        def alto(n):
            return max(n["h"], sum(alto(h) + _GY for h in hijos.get(n["id"], [])) - _GY)

        def poner(n, lado, nivel, y):
            t = alto(n)
            n["x"] = round(lado * (240 / 2 + _GX + (nivel - 1) * (_W + _GX)) - (n["w"] if lado < 0 else 0))
            n["y"] = round(y + t / 2 - n["h"] / 2)
            for h in hijos.get(n["id"], []):
                poner(h, lado, nivel + 1, y)
                y += alto(h) + _GY
        ramas = hijos.get(centro["id"], [])
        total, acc, corte = sum(alto(r) for r in ramas), 0.0, len(ramas)
        for i, r in enumerate(ramas):
            acc += alto(r)
            if acc >= total / 2:
                corte = i + 1
                break
        for lado, rs in ((1, ramas[:corte]), (-1, ramas[corte:])):
            y = -(sum(alto(r) + _GY for r in rs) - _GY) / 2
            for r in rs:
                poner(r, lado, 1, y)
                y += alto(r) + _GY
        centro["x"], centro["y"] = -120, round(-centro["h"] / 2)
    elif layout == "flujo" and edges:
        board_layout.flow(nodes, edges, down=down)
    else:
        gids = [g["id"] for g in c["groups"]]
        cols = [[n for n in nodes if n.get("group") == g] for g in gids]
        sueltas = [n for n in nodes if n.get("group") not in gids]
        k = max(1, min(4, round(len(sueltas) ** .5))) if sueltas else 0
        cols = [x for x in cols if x] + [sueltas[i::k] for i in range(k)]
        fila, y = 4 if len(cols) > 5 else len(cols), 0.0
        for i in range(0, len(cols), fila):
            for j, x in enumerate(cols[i:i + fila]):
                _columna(x, j * (_W + 72), None, y)
            y += max(sum(n["h"] + _GY for n in x) for x in cols[i:i + fila]) + 70
    dx, dy = x0 - min(n["x"] for n in nodes), y0 - min(n["y"] for n in nodes)
    for n in nodes:
        n["x"], n["y"] = n["x"] + dx, n["y"] + dy
    if layout != "mapa":                                             # en un mapa, las ramas en línea recta se leen mejor
        board_layout.route(nodes, edges)
    else:
        for e in edges:
            e.pop("points", None)


def _id(prefijo: str, usados: set[str]) -> str:
    k = 1 + max([int(m.group(1)) for u in usados if (m := re.fullmatch(prefijo + r"(\d+)", u))] + [0])
    usados.add(f"{prefijo}{k}")
    return f"{prefijo}{k}"


def build(job: Job, text: str, truncated: bool) -> Built:
    d, c = parse_json(text), copy.deepcopy(job.content)
    c = {**c, "nodes": c.get("nodes", []), "edges": c.get("edges", []), "groups": c.get("groups", [])}
    nids, eids, gids = {n["id"] for n in c["nodes"]}, {e.get("id", "") for e in c["edges"]}, {g["id"] for g in c["groups"] if "id" in g}
    if job.mode == "create":
        if len(items(d, "notes")) < 2:
            raise Retry("La pizarra está vacía. Devuelve {title, layout, groups, notes, links} con al menos 3 notas.")
        n0 = {"nodes": [], "edges": [], "groups": []}
        for i, g in enumerate(d.get("groups") if isinstance(d.get("groups"), list) else []):
            n0["groups"].append({"id": _id("g", gids), "label": plain(g, 60), "color": _PASTEL[(i + 1) % len(_PASTEL)]})
        mapa: dict[int, str] = {}
        plano = d.get("layout") if d.get("layout") in ("flujo", "columnas", "mapa") else "columnas"
        for i, x in enumerate(items(d, "notes"), 1):
            if not (t := plain(x.get("text"), 240)):
                continue
            tipo, forma = _TIPO.get(str(x.get("type")), ("note", None))
            k = integer(x.get("group")) or 0
            k = k if plano != "mapa" and 1 <= k <= len(n0["groups"]) else 0
            nid = _id("n", nids)
            mapa[integer(x.get("id")) or i] = nid
            color = "#d3e4fd" if forma == "rect" else "#fbdcd3" if forma == "diamond" else "#d8f0dc" if forma else _PASTEL[k % len(_PASTEL)]
            n0["nodes"].append({"id": nid, "kind": tipo, **({"shape": forma} if forma else {}), "text": t, "x": 0, "y": 0, "w": _W, "h": 80, "color": color,
                                **({"group": n0["groups"][k - 1]["id"]} if k else {})})
        for e in items(d, "links"):
            a, b = mapa.get(integer(e.get("from")) or 0), mapa.get(integer(e.get("to")) or 0)
            if a and b and a != b and not any(x["from"] == a and x["to"] == b for x in n0["edges"]):
                n0["edges"].append({"id": _id("e", eids), "from": a, "to": b, "label": plain(e.get("label"), 40)})
        if len(n0["nodes"]) < 2:
            raise Retry("La pizarra está vacía. Devuelve al menos 3 notas con texto.")
        if plano == "flujo" and not n0["edges"]:
            n0["edges"] = [{"id": _id("e", eids), "from": a["id"], "to": b["id"], "label": ""} for a, b in zip(n0["nodes"], n0["nodes"][1:], strict=False)]
        if plano == "mapa":
            unidas = {x for e in n0["edges"] for x in (e["from"], e["to"])}
            raiz = n0["nodes"][0]
            raiz["color"] = "#ffd98a"
            n0["edges"] += [{"id": _id("e", eids), "from": raiz["id"], "to": n["id"], "label": ""} for n in n0["nodes"][1:] if n["id"] not in unidas]
            n0["groups"] = []
        usados = {n.get("group") for n in n0["nodes"]}
        n0["groups"] = [g for g in n0["groups"] if g["id"] in usados]
        abajo = max([n["y"] + n["h"] for n in c["nodes"]] + [-60])                          # con contenido previo, lo nuevo va debajo
        arrange(n0, plano, y0=abajo + 120)
        nuevo = {**c, **{k: c[k] + n0[k] for k in ("nodes", "edges", "groups")}}
        return Built(nuevo, title=plain(d.get("title"), 80), counts={"notes": len(n0["nodes"])})

    orig = [n["id"] for n in c["nodes"]]
    por = {n["id"]: n for n in c["nodes"]}
    ref = {i: x for i, x in enumerate(orig, 1)}
    tocadas = 0

    def grupo(nombre) -> str | None:
        nombre = plain(nombre, 60)
        if not nombre:
            return None
        g = next((g for g in c["groups"] if str(g.get("label", "")).casefold() == nombre.casefold()), None)
        if g is None:
            g = {"id": _id("g", gids), "label": nombre, "color": _PASTEL[(len(c["groups"]) + 1) % len(_PASTEL)]}
            c["groups"].append(g)
        return g["id"]
    for x in items(d, "update"):
        n = por.get(ref.get(integer(x.get("n")) or 0, ""))
        if n is None:
            raise Retry(f"No existe la nota {x.get('n')}: hay {len(orig)}.")
        antes = dict(n)
        if (t := plain(x.get("text"), 400)):
            n["text"] = t
            n["h"] = max(n["h"], _alto(n))
        if (k := _COLOR.get(str(x.get("color") or "").strip().lower())) is not None:
            n["color"] = _PASTEL[k]
        if (g := grupo(x.get("group"))):
            n["group"] = g
        tocadas += n != antes
    for x in items(d, "add"):
        if not (t := plain(x.get("text"), 400)):
            continue
        junto = por.get(ref.get(integer(x.get("near")) or 0, "")) or (c["nodes"][-1] if c["nodes"] else None)
        g = grupo(x.get("group"))
        n = {"id": _id("n", nids), "kind": "note", "text": t, "x": 0, "y": 0, "w": _W, "h": 80, "color": (junto or {}).get("color") or _PASTEL[0], **({"group": g} if g else {})}
        n["h"] = _alto(n)
        en_grupo = [m for m in c["nodes"] if g and m.get("group") == g]
        base = max(en_grupo, key=lambda m: m["y"] + m["h"]) if en_grupo else junto
        n["x"], n["y"] = (base["x"], base["y"] + base["h"] + _GY) if base else (60, 60)
        for _ in range(400):                                          # primer hueco libre hacia abajo
            choca = next((m for m in c["nodes"] if m["x"] < n["x"] + n["w"] + 12 and n["x"] < m["x"] + m["w"] + 12 and m["y"] < n["y"] + n["h"] + 12 and n["y"] < m["y"] + m["h"] + 12), None)
            if choca is None:
                break
            n["y"] = choca["y"] + choca["h"] + _GY
        c["nodes"].append(n)
        por[n["id"]] = n
        if (k := integer(x.get("id"))) and k not in ref:
            ref[k] = n["id"]
        tocadas += 1
    for x in items(d, "disconnect"):
        a, b = ref.get(integer(x.get("from")) or 0), ref.get(integer(x.get("to")) or 0)
        n0 = len(c["edges"])
        c["edges"] = [e for e in c["edges"] if {e["from"], e["to"]} != {a, b}]
        tocadas += n0 - len(c["edges"])
    for x in items(d, "connect"):
        a, b = ref.get(integer(x.get("from")) or 0), ref.get(integer(x.get("to")) or 0)
        if a and b and a != b and not any(e["from"] == a and e["to"] == b for e in c["edges"]):
            c["edges"].append({"id": _id("e", eids), "from": a, "to": b, "label": plain(x.get("label"), 40)})
            tocadas += 1
    fuera = {ref[k] for k in map(integer, d.get("remove") or []) if k in ref}
    c["nodes"] = [n for n in c["nodes"] if n["id"] not in fuera]
    c["edges"] = [e for e in c["edges"] if e["from"] not in fuera and e["to"] not in fuera]
    tocadas += len(fuera)
    sueltos = {str(x).strip().casefold() for x in d.get("ungroup") or [] if isinstance(x, str)}
    quitar = {g["id"] for g in c["groups"] if str(g.get("label", "")).strip().casefold() in sueltos}
    c["groups"] = [g for g in c["groups"] if g["id"] not in quitar]
    for n in c["nodes"]:
        if n.get("group") in quitar:
            del n["group"]
    tocadas += len(quitar)
    vivos = {n.get("group") for n in c["nodes"]}
    antes_g = {g.get("id") for g in job.content.get("groups", []) if g.get("id") not in {n.get("group") for n in job.content["nodes"]}}
    c["groups"] = [g for g in c["groups"] if g.get("id") in vivos or g.get("id") in antes_g]
    if d.get("arrange") is True and c["nodes"]:
        arrange(c, "columnas" if any(n.get("group") for n in c["nodes"]) or not c["edges"] else "flujo")
        tocadas = tocadas or len(c["nodes"])
    if not tocadas or c == job.content:
        raise Retry("No has cambiado nada. Aplica lo que se pide.")
    return Built(c, counts={"notes": tocadas})
