"""aci.py — las cinco operaciones comunes a todos los entornos: inspeccionar, crear desde un Blueprint, cambiar UNA sección, mirar y exportar.

Un adaptador por tipo dice qué es una «sección» (diapositiva, apartado, pestaña, lienzo, grupo, gráfico o `<section>`) y cómo se sustituye.
`patch_section` ensaya el cambio y compara la huella de todas las demás secciones: si alguna varía, no se aplica. Lo que se guarda pasa por
`store.patch`, así que hereda validación, conflictos con la edición de la persona, historial y deshacer. Los nombres con punto de la
especificación (`env.inspect`) son `env_inspect` para el modelo: los nombres de herramienta de la app no admiten puntos."""
from __future__ import annotations

import copy
import hashlib
import json
import re
from html.parser import HTMLParser

from app.artifacts import assemble as A
from app.artifacts import contract, kinds
from app.artifacts.store import ArtifactError
from app.environments import blueprint as B
from app.environments import design_system as D
from app.environments.layers import MAX_IMAGE_B64


class AciError(ValueError):
    pass


def _hash(v) -> str:
    return hashlib.sha256(json.dumps(v, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()[:16]


def _short(t, n: int = 100) -> str:
    t = " ".join(str(t or "").split())
    return t if len(t) <= n else t[:n - 1] + "…"


# ── qué es una sección en cada tipo ───────────────────────────────────────────────────────────
def _doc_spans(blocks: list[dict]) -> list[tuple[int, int]]:
    """Apartados: cada encabezado del nivel más alto que se repite (o el 1) abre uno; lo que haya antes es el principio."""
    niveles = [b.get("level", 1) for b in blocks if b["type"] == "heading"]
    corte = next((n for n in (1, 2, 3) if niveles.count(n) > 1), min(niveles, default=1))
    ini = [i for i, b in enumerate(blocks) if b["type"] == "heading" and b.get("level", 1) <= corte]
    if not ini or ini[0]:
        ini = [0, *ini]
    return [(a, b) for a, b in zip(ini, [*ini[1:], len(blocks)], strict=True) if b > a]


class _Tops(HTMLParser):
    """Elementos de primer nivel (o hijos directos de <main>) con su posición exacta en el texto."""
    VOID = {"br", "hr", "img", "input", "rect", "circle", "ellipse", "line", "path", "polyline", "polygon", "stop"}

    def __init__(self, text: str):
        super().__init__(convert_charrefs=False)
        self.text, self.stack, self.out = text, [], []
        self.lines = [0]
        for m in re.finditer("\n", text):
            self.lines.append(m.end())
        self.feed(text)
        self.close()

    def _pos(self) -> int:
        n, c = self.getpos()
        return self.lines[n - 1] + c

    def _top(self) -> bool:
        return all(t == "main" for t, *_ in self.stack)

    def handle_starttag(self, tag, attrs):
        if tag in self.VOID or (self.get_starttag_text() or "").endswith("/>"):
            return
        self.stack.append((tag, self._pos(), dict(attrs), self._top()))

    def handle_startendtag(self, tag, attrs):
        return

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                t, a, attrs, top = self.stack[i]
                del self.stack[i:]
                if top and t not in ("main", "style", "script"):
                    self.out.append((a, self.text.index(">", self._pos()) + 1, t, attrs))
                return


def _page_parts(html: str) -> list[dict]:
    out, usados = [], set()
    for n, (a, b, tag, attrs) in enumerate(_Tops(html).out, 1):
        sid = attrs.get("id") or f"{tag}-{n}"
        if sid in usados:
            sid = f"{tag}-{n}"
        usados.add(sid)
        frag = html[a:b]
        texto = re.sub(r"<(style|script)\b.*?</\1>|<[^>]+>", " ", frag, flags=re.S)
        h = re.search(r"<h[1-6][^>]*>(.*?)</h[1-6]>", frag, re.S)
        out.append({"id": sid, "a": a, "b": b, "title": _short(re.sub(r"<[^>]+>", "", h.group(1)) if h else texto, 80), "value": frag, "text": _short(texto)})
    return out


def _parts(kind: str, c: dict) -> list[dict]:
    """[{id, title, value, text, layout?…}] en orden. `value` es TODO lo que pertenece a la sección."""
    if kind == "slides":
        from app.artifacts.export_map import slide_texts
        return [{"id": s.get("id") or f"slide-{i + 1}", "title": s.get("title", ""), "value": s, "text": _short(" · ".join(t for t in slide_texts(s, True) if t != s.get("title"))), "layout": s["layout"], "at": i} for i, s in enumerate(c["slides"])]
    if kind == "docs":
        out = []
        for n, (a, b) in enumerate(_doc_spans(c["blocks"]), 1):
            g = c["blocks"][a:b]
            cab = g[0] if g[0]["type"] == "heading" else None
            out.append({"id": g[0].get("id") or f"part-{n}", "title": cab["text"] if cab else "", "value": g, "a": a, "b": b, "blocks": [x["type"] for x in g],
                        "text": _short(next((x.get("text") for x in g[bool(cab):] if x.get("text")), ""))})
        return out
    if kind == "sheet":
        hojas = c["sheets"] if "sheets" in c else [{"name": "Hoja", **c}]
        return [{"id": s["name"], "title": s["name"], "value": s, "text": _short(" · ".join(str(v) for r in s["rows"][:4] for v in r if v not in (None, ""))), "at": i,
                 "rows": sum(any(v not in (None, "") for v in r) for r in s["rows"])} for i, s in enumerate(hojas)]
    if kind == "design":
        return [{"id": b["id"], "title": b.get("name", ""), "value": b, "text": _short(" · ".join(ly.get("text", "") for ly in b.get("layers") or [] if ly.get("text"))), "at": i,
                 "size": [b["width"], b["height"]], "layers": [{"id": ly["id"], "type": ly["type"], **({"text": _short(ly["text"], 60)} if ly.get("text") else {})} for ly in (b.get("layers") or [])[:40]]}
                for i, b in enumerate(c["artboards"])]
    if kind == "whiteboard":
        grupos = [(g["id"], g.get("label") or g["id"], g) for g in c.get("groups", []) if isinstance(g, dict)]
        sueltos = [n for n in c["nodes"] if not n.get("group")]
        out = [{"id": i, "title": t, "value": [g, [n for n in c["nodes"] if n.get("group") == i]]} for i, t, g in grupos] + ([{"id": "sueltos", "title": "", "value": [None, sueltos]}] if sueltos else [])
        for p in out:
            p["text"] = _short(" · ".join(n.get("text", "") for n in p["value"][1]))
            p["nodes"] = [{"id": n["id"], "text": _short(n.get("text"), 60)} for n in p["value"][1][:40]]
        return out
    if kind == "data":
        return [{"id": w["id"], "title": w.get("title", ""), "value": w, "text": _short(w["sql"]), "widget": w["kind"], "at": i} for i, w in enumerate(c["widgets"])]
    if kind == "page":
        return _page_parts(c["html"])
    raise AciError(f"tipo sin secciones: {kind}")


def sections(art: dict) -> list[dict]:
    """Índice de secciones para el modelo y la interfaz: id, título, resumen y huella (sin el contenido)."""
    return [{**{k: v for k, v in p.items() if k not in ("value", "at", "a", "b")}, "hash": _hash(p["value"])} for p in _parts(art["type"], art["content"])]


def find(art: dict, section_id: str) -> dict:
    ps = _parts(art["type"], art["content"])
    p = next((p for p in ps if p["id"] == section_id), None)
    if p is None:
        raise AciError(f"la sección «{str(section_id)[:40]}» no existe (hay: {', '.join(x['id'] for x in ps[:20])})")
    return p


def style_of(art: dict) -> D.Style:
    c = art["content"]
    if art["type"] == "slides":
        from app.artifacts.slide_view import style
        return style(c)
    if art["type"] == "docs":
        th = c.get("theme") or {}
        return D.from_content(th) or D.resolve("swiss_minimal", tokens={k: v for k, v in th.items() if k in D.COLORS})
    if art["type"] == "design":
        toks = c.get("tokens") or {}
        return D.resolve("swiss_minimal", tokens={k: v for k, v in toks.items() if D.hex6(v)})
    if art["type"] == "page":
        toks = dict(re.findall(r"(--[a-z0-9-]+):(#[0-9a-fA-F]{6})\b", c["html"][:6000]))
        return D.resolve("swiss_minimal", tokens=toks)
    return D.from_content(c.get("theme")) or D.resolve("swiss_minimal")


def formula_errors(content: dict) -> list[str]:
    from app.artifacts import sheet_engine as E
    return [f"«{h['name']}»!{E.col_name(c)}{r + 1} da {v}" for h in E.evaluate_book(content)["sheets"] for r, fila in enumerate(h["values"]) for c, v in enumerate(fila)
            if isinstance(v, str) and v in E.F.ERRORS and v != "#N/A"]


# ── 1. inspeccionar ───────────────────────────────────────────────────────────────────────────
def inspect(store, aid: str) -> dict:
    art = store.get(aid)
    st = style_of(art) if art["type"] in ("slides", "docs", "design", "page") or art["content"].get("theme") else None
    return {"id": art["id"], "type": art["type"], "title": art["title"], "revision": art["revision"], "sections": sections(art), "formats": list(kinds.get(art["type"]).formats),
            **({"style": {"theme": st.theme, "primary": st.colors["primary"], "background": st.colors["background"]}} if st else {})}


# ── 2. crear desde un brief ───────────────────────────────────────────────────────────────────
def style_for(theme: str | None, brand: dict | None = None, tokens: dict | None = None) -> D.Style:
    return D.resolve(theme, brand, tokens)


def assemble(store, bp: B.Blueprint, st: D.Style, *, preset: str | None = None, actor: str = "agent", project_id: str | None = None) -> dict:
    """Monta el Blueprint y lo guarda como artefacto nuevo."""
    art = store.create(bp.env_type, bp.title, A.build(bp, st, preset=preset), actor=actor)
    if project_id:
        store.set_project(art["id"], project_id)
    return store.get(art["id"])


# ── 3. cambiar una sección ────────────────────────────────────────────────────────────────────
def _as_section(payload: dict, sid: str) -> B.Section | None:
    if not isinstance(payload, dict) or "layout_id" not in payload:
        return None
    limpio = re.sub(r"[^a-z0-9_-]", "-", sid.lower())[:24]
    try:
        return B.Section.model_validate({**payload, "id": limpio if re.match(r"[a-z]", limpio) else f"s{limpio}"[:24]})
    except Exception as exc:                                                     # noqa: BLE001 — pydantic explica el campo exacto
        raise AciError(B._explain(exc) if hasattr(exc, "errors") else str(exc)) from exc


def _only(payload: dict, allowed: tuple[str, ...], what: str) -> None:
    extra = set(payload) - set(allowed)
    if extra or not payload:
        raise AciError(f"«content» para {what} admite: {', '.join(allowed)}" + (f" (sobra {', '.join(sorted(extra))[:80]})" if extra else ""))


def _ops(art: dict, p: dict, payload) -> list[dict]:
    """Operaciones que sustituyen SOLO la sección `p`."""
    kind, c, lang = art["type"], art["content"], art["content"].get("lang", "es")
    if isinstance(payload, str) and kind == "docs":
        payload = {"markdown": payload}
    elif isinstance(payload, str) and kind == "page":
        payload = {"html": payload}
    if not isinstance(payload, dict):
        raise AciError("«content» es un objeto")
    s = _as_section(payload, p["id"])
    if kind == "slides":
        i = p["at"]
        if s:
            nueva = A.slide_of(s)
            if p["value"].get("id"):
                nueva["id"] = p["value"]["id"]
            else:
                nueva.pop("id")
            if p["value"].get("notes") and not s.notes:
                nueva["notes"] = p["value"]["notes"]
            return [{"op": "set", "path": f"/slides/{i}", "value": nueva}]
        if "id" in payload:
            raise AciError("el id de una sección no se cambia")
        return [{"op": "update_slide", "index": i, "fields": payload}]
    if kind == "docs":
        if s:
            nivel = p["value"][0].get("level", 1) if p["value"][0]["type"] == "heading" else 1
            nuevos = A.blocks_of(s, lang, level=nivel)
        else:
            _only(payload, ("markdown", "blocks"), "un apartado")
            nuevos = kinds.get("docs").from_markdown(str(payload["markdown"]))["blocks"] if "markdown" in payload else payload["blocks"]
        if not isinstance(nuevos, list) or not nuevos or not all(isinstance(b, dict) for b in nuevos):
            raise AciError("un apartado necesita al menos un bloque")
        con_ids = any(b.get("id") for b in c["blocks"])
        nuevos = [{k: v for k, v in b.items() if k != "id"} for b in nuevos]
        if con_ids:                                                             # el apartado conserva su id: es el de su primer bloque
            from app.artifacts.kinds.docs import reassign_ids
            nuevos = reassign_ids(p["value"], nuevos)
            if p["value"][0].get("id"):
                quien = next((b for b in nuevos[1:] if b["id"] == p["value"][0]["id"]), None)
                if quien:
                    quien["id"] = nuevos[0]["id"]
                nuevos[0]["id"] = p["value"][0]["id"]
        resto_antes, resto_despues = c["blocks"][:p["a"]], c["blocks"][p["b"]:]
        # Añadir antes de quitar: el documento nunca se queda sin bloques a mitad del parche.
        quitar = [{"op": "remove", "path": f"/blocks/{len(resto_antes)}"} for _ in p["value"]]
        poner = [{"op": "add", "path": f"/blocks/{p['a'] + k}", "value": b} for k, b in enumerate(nuevos)]
        return quitar + poner if resto_antes or resto_despues else [{"op": "set", "path": "/blocks", "value": nuevos}]
    if kind == "sheet":
        v2, hoja = "sheets" in c, copy.deepcopy(p["value"])
        if s:
            hoja = A.sheet_of(s, hoja["name"], lang)
        else:
            _only(payload, ("cells", "rows"), "una pestaña")
            if "rows" in payload:
                filas = payload["rows"]
                if not isinstance(filas, list) or not all(isinstance(r, list) for r in filas) or not filas:
                    raise AciError("«rows» es una lista de filas")
                hoja["rows"] = filas
                hoja["columns"] = max(hoja["columns"], *(len(r) for r in filas))
            else:
                celdas = payload["cells"]
                if not isinstance(celdas, dict) or not celdas:
                    raise AciError("«cells» es un objeto {\"B2\": valor}")
                nombre = "'" + p["value"]["name"].replace("'", "''") + "'!" if v2 else ""
                return [{"op": "cell_set", "ref": nombre + str(ref), "value": v} for ref, v in celdas.items()]
        if v2:
            return [{"op": "set", "path": f"/sheets/{p['at']}", "value": hoja}]
        return [{"op": "set", "path": f"/{k}", "value": hoja[k]} for k in ("columns", "rows")]
    if kind == "design":
        b = p["value"]
        if s:
            nuevo = A.board_of(s, style_of(art), b["width"], b["height"], lang)
            return [{"op": "set", "path": f"/artboards/{p['at']}", "value": {**nuevo, "id": b["id"]}}]
        _only(payload, ("layers", "background", "name"), "un lienzo")
        out = [{"op": "add", "path": f"/artboards/{p['at']}/{k}", "value": payload[k]} for k in ("background", "name") if k in payload]
        capas = payload.get("layers", {})
        if not isinstance(capas, dict):
            raise AciError("«layers» es un objeto {id de capa: {campo: valor}}")
        return out + [{"op": "update_node", "artboard": b["id"], "id": i, "fields": f} for i, f in capas.items()]
    if kind == "whiteboard":
        g, notas = p["value"]
        propias = {n["id"] for n in notas}
        if s:
            if g is None:
                raise AciError("las notas sueltas se cambian con «nodes»")
            x, y = min((n["x"] for n in notas), default=60), min((n["y"] for n in notas), default=80)
            nn, ee, gg, _ = A.group_of(s.model_copy(update={"id": g["id"]}), style_of(art), int(x), int(y))
            ajenos = {n["id"] for n in c["nodes"]} - propias
            if {n["id"] for n in nn} & ajenos:
                raise AciError("los ids de las notas nuevas ya se usan en otro grupo")
            vivos = ajenos | {n["id"] for n in nn}
            tocan = [e for e in c["edges"] if not (e["from"] in propias and e["to"] in propias) and e["from"] in vivos and e["to"] in vivos]
            return [{"op": "set", "path": "/groups", "value": [{**x_, "label": gg["label"]} if x_ is g else x_ for x_ in c["groups"]]},
                    {"op": "set", "path": "/nodes", "value": [n for n in c["nodes"] if n["id"] in ajenos] + nn}, {"op": "set", "path": "/edges", "value": tocan + ee}]
        _only(payload, ("nodes", "label"), "un grupo")
        notas_n = payload.get("nodes", {})
        if not isinstance(notas_n, dict) or set(notas_n) - propias:
            raise AciError("«nodes» es un objeto {id de nota de ESTE grupo: {campo: valor}}")
        out = [{"op": "update_node", "id": i, "fields": f} for i, f in notas_n.items()]
        if "label" in payload:
            if g is None:
                raise AciError("las notas sueltas no tienen rótulo")
            out.append({"op": "add", "path": f"/groups/{c['groups'].index(g)}/label", "value": str(payload["label"])[:80]})
        return out
    if kind == "data":
        if s:
            nuevos = A.widgets_of(s)
            if not nuevos:
                raise AciError("en Datos la sección lleva su «sql»")
            payload = {k: v for k, v in nuevos[0].items() if k != "id"}
        return [{"op": "update_widget", "id": p["id"], "fields": payload}]
    if s:
        frag = A.html_of(s, style_of(art), lang).replace(f"<section id='{s.id}'", f"<section id='{p['id']}'", 1)
    else:
        _only(payload, ("html",), "una sección de página")
        frag = str(payload["html"])
        dentro = _page_parts(frag)
        if len(dentro) != 1:
            raise AciError("«html» es UN elemento (por ejemplo <section>…</section>)")
    return [{"op": "set", "path": "/html", "value": c["html"][:p["a"]] + frag + c["html"][p["b"]:]}]


def prepare_section(art: dict, section_id: str, content) -> list[dict]:
    """Operaciones comprobadas: aplicadas en seco, todas las demás secciones siguen byte a byte igual."""
    p = find(art, section_id)
    ops = _ops(art, p, content)
    antes = _parts(art["type"], art["content"])
    k = next(i for i, x in enumerate(antes) if x["id"] == section_id)
    try:
        nuevo = contract.dry_run(art["type"], art["content"], ops)
    except (ValueError, TypeError) as exc:
        raise AciError(str(exc)) from exc
    despues = _parts(art["type"], nuevo)
    h1, h2 = [_hash(x["value"]) for x in antes], [_hash(x["value"]) for x in despues]
    cola = len(antes) - k - 1
    if h2[:k] != h1[:k] or (cola and h2[-cola:] != h1[k + 1:]) or len(h2) < k + cola:
        raise AciError("el cambio tocaría otras secciones: no se aplica")
    return ops


def patch_section(store, aid: str, section_id: str, content, *, base_revision: int | None = None, actor: str = "agent", guard=None) -> dict:
    art = store.get(aid)
    base = base_revision or art["revision"]
    if base != art["revision"]:                                                  # se calcula sobre lo que se leyó; si la persona tocó lo mismo, conflicto
        art = {**art, "content": store.revision_content(aid, base) if base < art["revision"] else art["content"]}
    ops = prepare_section(art, section_id, content)
    if guard:
        guard(store, aid, ops)
    new = store.patch(aid, base, ops, actor=actor)
    return {"id": aid, "revision": new["revision"], "section": section_id, "sections": sections(new)}


# ── 4. cambiar el estilo sin tocar el contenido ──────────────────────────────────────────────
def _recolor(v, mapa: dict[str, str]):
    if isinstance(v, dict):
        return {k: _recolor(x, mapa) for k, x in v.items()}
    if isinstance(v, list):
        return [_recolor(x, mapa) for x in v]
    return mapa.get(v.lower(), v) if isinstance(v, str) and len(v) == 7 and v[0] == "#" else v


def restyle_content(kind: str, art: dict, st: D.Style) -> dict:
    """El contenido con otro estilo. En lienzos, pizarras y páginas cambian los colores que ERAN del estilo anterior; los que puso la persona se quedan."""
    c = art["content"]
    if kind in ("slides", "docs", "sheet", "data"):
        if kind == "sheet" and "sheets" not in c:
            raise AciError("esta hoja es del formato antiguo, de una sola pestaña: añade otra pestaña y podrá llevar tema")
        master = {"master": c["theme"]["master"]} if kind == "slides" and (c.get("theme") or {}).get("master") else {}
        return {**c, "theme": {**D.to_content(st), **master}}
    antes = style_of(art)
    mapa = {}
    for k in ("text", "background", "surface", "primary", "accent", "muted", "border", *(x for x in antes.colors)):       # si dos papeles compartían color, manda el primero
        mapa.setdefault(antes.colors[k].lower(), st.colors[k])
    if kind == "whiteboard":
        return {**_recolor(c, mapa), "theme": D.to_content(st)}
    if kind == "design":
        from app.environments.scene import deep, panel
        lienzos = []
        for b in c["artboards"]:
            nombres = {ly.get("name") for ly in b.get("layers") or []}
            sangre = str(b.get("background") or "").lower() == deep(antes)["bg"].lower() != antes.colors["background"].lower() or (antes.dark and "motivo" in nombres and "panel" not in nombres)
            pieza = deep if sangre else panel                                     # las portadas y los paneles usan mezclas del tema, no solo sus colores base
            derivados = {v.lower(): pieza(st)[k] for k, v in pieza(antes).items()}
            n = _recolor({k: v for k, v in b.items() if k != "source"}, {**mapa, **derivados} if sangre else {**derivados, **mapa})
            if b.get("source") and "layers" in n:
                from app.environments.layers import svg_from_board
                n["source"] = svg_from_board(n)
            elif b.get("source"):
                n["source"] = b["source"]
            lienzos.append(n)
        return {**c, "artboards": lienzos, "tokens": {**(c.get("tokens") or {}), **{k: v for k, v in D.css_tokens(st).items() if v.startswith("#")}}}
    nuevas = D.css_tokens(st)
    html = re.sub(r"(--[a-z0-9-]+)(\s*:\s*)([^;}\"]+)", lambda m: m[1] + m[2] + nuevas[m[1]] if m[1] in nuevas and (m[1].startswith("--font-") or m[3].strip().startswith("#")) else m[0], c["html"])
    if html == c["html"]:
        raise AciError("esta página no usa variables de color: pídele a Andromeda que la rehaga con el tema")
    return {**c, "html": html}


def restyle(store, aid: str, st: D.Style, *, actor: str = "user") -> dict:
    art = store.get(aid)
    nuevo = restyle_content(art["type"], art, st)
    if nuevo == art["content"]:
        return art
    ops = [{"op": "set" if k in art["content"] else "add", "path": f"/{k}", "value": v} for k, v in nuevo.items() if art["content"].get(k) != v]
    return store.patch(aid, art["revision"], ops, actor=actor)


# ── 5. exportar ───────────────────────────────────────────────────────────────────────────────
def cut_background(store, aid: str, section_id: str, layer_id: str, text: str = "", *, base_revision: int | None = None, actor: str = "user", guard=None) -> dict:
    """Quita el fondo (o deja solo lo que nombra `text`) de una imagen del lienzo. Devuelve el artefacto y con qué método se hizo."""
    import base64

    from app.vision import core
    art = store.get(aid)
    p = find(art, section_id)
    capas = p["value"].get("layers") if art["type"] == "design" else None
    i = next((k for k, ly in enumerate(capas or []) if ly["id"] == layer_id and ly["type"] == "image"), None)
    if i is None:
        raise AciError("esa capa no es una imagen de un lienzo")
    try:
        r = core.segment_by_text(base64.b64decode(capas[i]["src"].split(",", 1)[1]), text)
    except core.VisionError as exc:
        raise AciError(str(exc)) from exc
    im = r["image"]
    while True:
        src = "data:image/png;base64," + base64.b64encode(core.png(im)).decode()
        if len(src) <= MAX_IMAGE_B64 or max(im.size) < 200:
            break
        im = im.resize((im.width * 3 // 4, im.height * 3 // 4))              # el PNG con transparencia pesa más que el JPEG de partida
    ops = [{"op": "set", "path": f"/artboards/{p['at']}/layers/{i}/src", "value": src}]
    if guard:
        guard(store, aid, ops)
    new = store.patch(aid, art["revision"] if base_revision is None else base_revision, ops, actor=actor)
    return {"artifact": new, "method": r["method"], "confident": r["confident"], "coverage": r["coverage"]}


def export(store, aid: str, fmt: str) -> tuple[bytes, str, str]:
    """Archivo final. Una hoja con una fórmula rota no sale por aquí: el agente la arregla antes de entregar (la persona sí puede bajarla)."""
    try:
        art = store.get(aid)
        if art["type"] == "sheet" and (malas := formula_errors(art["content"])):
            raise AciError("hay fórmulas con error, corrígelas antes de exportar: " + "; ".join(malas[:6]))
        return store.export(aid, fmt)
    except ArtifactError as exc:
        raise AciError(str(exc)) from exc
