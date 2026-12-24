"""design_guide.py — el `DESIGN.md` de cada proyecto: dónde vive, cómo se aplica y qué hace al crear y al revisar.

Con proyecto, `<datos>/projects/<id>/DESIGN.md`, a la par de `design_system.json` (los mismos colores y letras: guardar uno pone al día el
otro). Sin proyecto, junto al propio artefacto. Las reglas de color están en `environments/design_system_guard.py`."""
from __future__ import annotations

import re
from pathlib import Path

from app.artifacts import aci, contract
from app.artifacts import design_system as _ds
from app.environments import design_system as D
from app.environments import design_system_guard as G
from app.platform_support import paths as _paths

KINDS = ("slides", "docs", "sheet", "data", "design", "whiteboard", "page")
# Quien nombra un color en su petición lo quiere así: la guía no se lo corrige.
_PIDE_COLOR = re.compile(r"\b(?:color\w*|colour\w*|farb\w*|couleur\w*|rojo|roja|azul|verde|amarill\w*|naranja|morad\w*|violeta|rosa|negr\w|blanc\w?|gris\w*|marr[óo]n|dorad\w*|red|blue|green|yellow|orange|purple|pink|"
                         r"black|white|gr[ae]y|brown|gold\w*|vermell\w*|blau|verd|groc|taronja|rot\w*|grün\w*|gelb\w*|schwarz\w*|weiß\w*|rouge|bleu\w*|vert\w*|jaune)\b|#[0-9a-f]{3,6}\b|颜色|红|蓝|绿|黄|黑|白", re.I)


def _project(art: dict) -> str | None:
    """El proyecto del artefacto, si es uno de verdad: los importados pueden traer un nombre que no lo es."""
    from app.memory.projects import _ID_OK
    pid = art.get("project_id")
    return pid if pid and _ID_OK.match(str(pid)) else None


def _file(store, art: dict) -> Path:
    pid = _project(art)
    return _ds.guide_file(_paths.data_dir(), pid) if pid else store.folder(art["id"]) / "DESIGN.md"


def load(store, art: dict) -> G.Guide | None:
    """La guía que manda sobre este artefacto, o None si nadie ha escrito ninguna. Una guía rota no bloquea el trabajo: se avisa al abrirla."""
    try:
        return G.parse(_file(store, art).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        pass
    except G.GuideError:
        return None
    if _project(art):                                                            # solo hay tokens: valen como guía
        sis = _ds.DesignSystemStore(_paths.data_dir()).get(art["project_id"])
        tokens = {k: v for k, v in sis["tokens"].items() if k.removeprefix("--") in D.COLORS and D.hex6(v)}
        if tokens:
            letras = {f["role"]: f["family"] for f in sis["fonts"]}
            return G.Guide(D.overlay(D.resolve(None, tokens=tokens), {}, letras))
    return None


def read(store, aid: str) -> dict:
    """Para el editor: el texto guardado o, si no hay, el que describe el estilo que ya lleva."""
    art = store.get(aid)
    f, error = _file(store, art), ""
    try:
        text, exists = f.read_text(encoding="utf-8"), True
    except (OSError, UnicodeDecodeError):
        text, exists = "", False
    try:
        g = G.parse(text) if exists else load(store, art) or G.Guide(aci.style_of(art))
    except G.GuideError as exc:
        g, error = G.Guide(aci.style_of(art)), str(exc)
    return {"text": text or G.render(g.style, notes=g.notes), "exists": exists, "scope": "project" if _project(art) else "artifact", "error": error,
            "colors": g.palette, "tints": G.tints(g.style), "fonts": {k: v[0] for k, v in g.style.fonts.items()}, "theme": g.style.theme, "off": len(G.check(art["type"], art["content"], g))}


def save(store, aid: str, text: str) -> dict:
    """Guarda la guía si se puede usar. En un proyecto actualiza también sus tokens, que es lo que leen las herramientas del agente."""
    art, g = store.get(aid), G.parse(text)
    f = _file(store, art)
    from app.data.version_store import atomic_write
    f.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(f, text.encode("utf-8"))
    if _project(art):
        s = _ds.DesignSystemStore(_paths.data_dir())
        sis, c = s.get(art["project_id"]), g.style.colors
        s.put(art["project_id"], {"tokens": {**sis["tokens"], **{f"--{k}": c[k] for k in G.ROLES}}, "logos": sis["logos"],
                                  "fonts": [x for x in sis["fonts"] if x["role"] not in G.FONT_ROLES] + [{"role": r, "family": g.style.fonts[r][0]} for r in G.FONT_ROLES]}, guide=False)
    return read(store, aid)


def forget(store, aid: str) -> None:
    _file(store, store.get(aid)).unlink(missing_ok=True)


def check(store, aid: str) -> list[dict]:
    art = store.get(aid)
    g = load(store, art) or G.Guide(aci.style_of(art))
    return G.check(art["type"], art["content"], g)


def fix(store, aid: str) -> tuple[dict, int]:
    """Lleva el artefacto a la guía en una sola revisión que se puede deshacer."""
    from app.artifacts import gen, kinds
    art = store.get(aid)
    g = load(store, art) or G.Guide(aci.style_of(art))
    nuevo, n = conform(art["type"], art["content"], g)
    if not n:
        return art, 0
    ops = gen.diff_ops(art["content"], kinds.get(art["type"]).validate(nuevo))
    contract.dry_run(art["type"], art["content"], ops)
    return store.patch(aid, art["revision"], ops, actor="user"), n


def conform(kind: str, content: dict, g: G.Guide) -> tuple[dict, int]:
    """El contenido dentro de la guía. El dibujo guardado de cada mesa se vuelve a sacar de sus capas."""
    nuevo, n = G.fix(kind, content, g)
    if n and kind == "design":
        from app.environments.layers import svg_from_board
        for b in nuevo["artboards"]:
            if "layers" in b:
                b["source"] = svg_from_board(b)
    return nuevo, n


def after(kind: str, content: dict, g: G.Guide, *, created: bool, ask: str) -> tuple[dict, int]:
    """Lo recién generado, con el estilo de la guía. En un retoque solo se corrige si la petición no hablaba de colores."""
    if created and kind in ("design", "whiteboard", "page"):                              # los demás ya nacen con el tema de la guía
        try:
            content = aci.restyle_content(kind, {"type": kind, "content": content}, g.style)
        except aci.AciError:
            pass                                                                          # página sin variables: lo arregla la comprobación
    return (content, 0) if not created and _PIDE_COLOR.search(ask) else conform(kind, content, g)


def directions(store, aid: str, ask: str = "") -> list[dict]:
    """Tres estilos distintos con la primera vista de ESTE trabajo dibujada en cada uno. No guarda nada: se aplica el que se elija."""
    from app.artifacts import visual
    from app.environments import scene
    from app.environments.layers import svg_from_board
    art = store.get(aid)
    texto = f"{ask} {art['title']} {art['content'].get('title') or ''}"
    actual = D.from_content(art["content"].get("theme"))
    nombres = {t["id"]: t for t in D.catalog()}

    def muestra(st: D.Style) -> str:
        lista = {"slides": "slides", "design": "artboards"}.get(art["type"])
        if lista and art["content"].get(lista):
            try:
                uno = {**art, "content": {**art["content"], lista: art["content"][lista][:1]}}              # solo la primera: es una muestra
                tablero = next((v["board"] for v in visual.views(store, {**uno, "content": aci.restyle_content(art["type"], uno, st)}) if v.get("board")), None)
                if tablero:
                    return svg_from_board(tablero)
            except (ValueError, KeyError):
                pass
        titulo = str(art["content"].get("title") or art["title"] or ask)[:90]
        return svg_from_board(scene.compose({"layout_id": "hero", "title": titulo, "subtitle": nombres[st.theme]["name"]}, st, logo=False).board)
    return [{"theme": st.theme, "name": st.name, "description": nombres[st.theme]["description"], "colors": [st.colors[k] for k in ("background", "text", "primary", "accent")], "font": st.fonts["heading"][0],
             "preview": muestra(st)} for st in G.directions(texto, actual)]
