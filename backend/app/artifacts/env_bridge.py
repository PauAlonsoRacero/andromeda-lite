"""env_bridge.py — llevar una sección (o todo) de un entorno a otro con el mismo estilo y dejando escrito de dónde sale.

La moneda común es la sección del Blueprint: cada tipo sabe leerse como secciones (`to_sections`) y montarse desde ellas (`assemble`). La
procedencia va en dos sitios: a la vista, como «Fuente» de la sección, y en `provenance.json` del destino (artefacto, revisión, sección,
huella y, si viene de Datos, la consulta SQL y el identificador del conjunto)."""
from __future__ import annotations

import datetime as _dt
import re

from app.artifacts import aci, provenance
from app.artifacts import assemble as A
from app.environments import blueprint as B
from app.environments import design_system as D

_INLINE = re.compile(r"\*\*([^*]+)\*\*|(?<!\*)\*([^*]+)\*(?!\*)|`([^`]+)`|\[([^\]]+)\]\([^)\s]+\)")


def _plain(t) -> str:
    return " ".join(_INLINE.sub(lambda m: next(g for g in m.groups() if g), str(t or "")).split())


def _sec(sid: str, d: dict) -> dict:
    limpio = re.sub(r"[^a-z0-9_-]", "-", sid.lower())[:22]
    return {"id": limpio if re.match(r"[a-z]", limpio) else f"s{limpio}", **{k: v for k, v in d.items() if v not in (None, "", [], {})}}


def _points(items: list[str]) -> dict:
    items = [B._cut(_plain(i), 160) for i in items if _plain(i)][:12]           # noqa: SLF001
    if len(items) >= 2:
        m = (len(items) + 1) // 2
        return {"layout_id": "split_50_50", "left": items[:m], "right": items[m:]}
    return {"layout_id": "hero", "subtitle": items[0] if items else ""}


def _table(header: list, rows: list) -> dict | None:
    ncol = min(8, max([len(header)] + [len(r) for r in rows] + [0]))
    if not rows or not ncol:
        return None
    fila = lambda r: [B._cut(_plain("" if v is None else v), 80) for v in [*r, *[""] * ncol][:ncol]]      # noqa: E731, SLF001
    return {"header": fila(header), "rows": [fila(r) for r in rows[:12]]}


def to_sections(art: dict, cache: dict | None = None) -> list[dict]:
    """El artefacto como secciones de Blueprint. Lo que no cabe en una diapositiva se resume a sus primeras filas o frases, y se dice en `cut`."""
    kind, c, out = art["type"], art["content"], []
    parts = aci._parts(kind, c)                                                 # noqa: SLF001
    if kind == "slides":
        for p in parts:
            d = A.section_of(p["value"])
            if d["layout_id"] in ("bullets", "image"):
                d = {"title": d.get("title", ""), **_points(d.get("points") or [])}
            if d["layout_id"] == "split_50_50" and not (d.get("left") and d.get("right")):
                d = {**d, **_points([*d.get("left", []), *d.get("right", [])])}
            out.append(_sec(p["id"], d))
    elif kind == "docs":
        for p in parts:
            g, d = p["value"], {"title": B._cut(_plain(p["title"]), 120)}         # noqa: SLF001
            tab = next((b for b in g if b["type"] == "table"), None)
            gra = next((b for b in g if b["type"] == "chart"), None)
            cita = next((b for b in g if b["type"] == "callout"), None)
            items = [i if isinstance(i, str) else i.get("text", "") for b in g if b["type"] == "list" for i in b.get("items", [])]
            parr = [b.get("text", "") for b in g if b["type"] == "paragraph" and not str(b.get("text", "")).startswith("*")]
            if gra:
                d |= {"layout_id": "data_story", "chart": gra["chart"], "points": [B._cut(_plain(x), 160) for x in items[:4]]}      # noqa: SLF001
            elif tab and (t := _table(tab.get("header") or [], tab.get("rows") or [])):
                d |= {"layout_id": "comparison_table", "table": t}
                if len(tab["rows"]) > 12:
                    d["cut"] = f"{len(tab['rows'])} filas, se llevan 12"
            elif cita and not items:
                d |= {"layout_id": "quote_full", "quote": B._cut(_plain(cita["text"]).strip("«»"), 300)}                             # noqa: SLF001
            else:
                d |= _points(items or parr)
            out.append(_sec(p["id"], d))
    elif kind == "sheet":
        from app.artifacts import sheet_engine as E
        libro = E.evaluate_book(c)
        for i, p in enumerate(parts):
            filas = [r for r in libro["sheets"][i]["values"] if any(v not in (None, "") for v in r)]
            titulo = p["title"]
            if filas and sum(v not in (None, "") for v in filas[0]) == 1 and len(filas) > 2:
                titulo, filas = str(filas[0][0] or titulo), filas[1:]
            ancho = max((j + 1 for r in filas for j, v in enumerate(r) if v not in (None, "")), default=0)
            t = _table(filas[0][:ancho], [r[:ancho] for r in filas[1:]]) if len(filas) > 1 else None
            d = {"title": B._cut(titulo, 120)}                                   # noqa: SLF001
            d |= {"layout_id": "comparison_table", "table": t} if t else {"layout_id": "hero"}
            if t and len(filas) > 13:
                d["cut"] = f"{len(filas) - 1} filas, se llevan 12"
            out.append(_sec(f"h{i + 1}", d))
    elif kind == "data":
        filas = {w["id"]: w for w in (cache or {}).get("widgets", [])}
        for p in parts:
            w, r = p["value"], filas.get(p["id"]) or {}
            if r.get("error") or not r.get("rows"):
                raise aci.AciError(f"el gráfico «{w.get('title') or w['id']}» no tiene datos calculados: actualiza el panel antes de enviarlo")
            cols, rows = r["columns"], r["rows"]
            d = {"title": B._cut(w.get("title") or w["id"], 120), "sql": w["sql"], "source": B._cut(f"{c['source']} · SQL", 200)}      # noqa: SLF001
            nums = [j for j in range(1, len(cols)) if all(isinstance(x[j], (int, float)) and not isinstance(x[j], bool) for x in rows)][:5]
            if w["kind"] in ("bar", "line", "pie") and nums:
                usar = rows[:20]
                d |= {"layout_id": "data_story", "chart": {"kind": w["kind"], "categories": [str(x[0])[:60] for x in usar], "series": [{"name": str(cols[j])[:60], "values": [x[j] for x in usar]} for j in nums]}}
            else:
                d |= {"layout_id": "comparison_table", "table": _table(cols, rows)}
            tope = 20 if d["layout_id"] == "data_story" else 12
            if len(rows) > tope or r.get("truncated"):
                d["cut"] = f"{len(rows)}{'+' if r.get('truncated') else ''} filas, se llevan {tope}"
            out.append(_sec(p["id"], d))
    elif kind == "whiteboard":
        for p in parts:
            notas = p["value"][1]
            textos = [n.get("text", "") for n in notas if _plain(n.get("text", "")) != _plain(p["title"])]
            ids = {n["id"] for n in notas}
            cadena = sum(e["from"] in ids and e["to"] in ids for e in c["edges"])
            d = {"title": B._cut(p["title"], 120)}                               # noqa: SLF001
            if cadena and 2 <= len(textos) <= 6:
                d |= {"layout_id": "timeline", "steps": [{"title": B._cut(_plain(t.split("\n")[0]), 80), "text": B._cut(_plain(" ".join(t.split("\n")[1:])), 160)} for t in textos]}       # noqa: SLF001
            else:
                d |= _points(textos)
            out.append(_sec(p["id"], d))
    elif kind == "design":
        for p in parts:
            t = sorted((ly for ly in p["value"].get("layers") or [] if _plain(ly.get("text"))), key=lambda ly: -ly.get("fontSize", 0))
            out.append(_sec(p["id"], {"layout_id": "hero", "title": B._cut(_plain(t[0]["text"] if t else p["title"]), 120), "subtitle": B._cut(_plain(" ".join(ly["text"] for ly in t[1:3])), 200)}))      # noqa: SLF001
    else:
        for p in parts:
            li = re.findall(r"<li[^>]*>(.*?)</li>", p["value"], re.S)
            limpio = [re.sub(r"<[^>]+>", " ", x) for x in li or re.findall(r"<p[^>]*>(.*?)</p>", p["value"], re.S)]
            out.append(_sec(p["id"], {"title": B._cut(p["title"], 120), **_points(limpio)}))      # noqa: SLF001
    titulo = B._cut(art["title"], 120) or "·"                                    # noqa: SLF001
    return [{**d, **({"title": titulo} if not d.get("title") and d["layout_id"] != "quote_full" else {})} for d in out]


def _origin(store, art: dict, sid: str | None, secs: list[dict]) -> dict:
    row = {"from": art["id"], "type": art["type"], "title": art["title"], "revision": art["revision"], "section": sid, "sha256": store.content_hash(art["content"]),
           "at": _dt.datetime.now().astimezone().isoformat(timespec="seconds")}
    sql = [{"section": s["id"], "sql": s["sql"]} for s in secs if s.get("sql")]
    if sql:
        row |= {"source": art["content"]["source"], "queries": sql, "dataset": (store.load_data_cache(art["id"]) or {}).get("dataset")}
    return {k: v for k, v in row.items() if v is not None}


def send(store, aid: str, to: str, *, section_id: str | None = None, target_id: str | None = None, style: D.Style | None = None, preset: str | None = None, actor: str = "user") -> dict:
    """Lleva `aid` (o una sección) al entorno `to`: un artefacto nuevo, o secciones añadidas al final de `target_id`."""
    if to not in B.ENVS or to == "data":
        raise aci.AciError("destino no admitido (Datos solo lee archivos del proyecto)" if to == "data" else f"entorno desconocido «{str(to)[:20]}»")
    art = store.get(aid)
    cache = store.load_data_cache(aid) if art["type"] == "data" else None
    if section_id is not None:
        k = next((i for i, p in enumerate(aci._parts(art["type"], art["content"])) if p["id"] == section_id), None)      # noqa: SLF001
        if k is None:
            aci.find(art, section_id)
    else:
        k = None
    if k is not None and art["type"] == "data":                                  # solo la que se envía tiene que estar calculada
        art_src = {**art, "content": {**art["content"], "widgets": [art["content"]["widgets"][k]]}}
        secs = to_sections(art_src, cache)
    else:
        secs = to_sections(art, cache)
        secs = secs if k is None else [secs[k]]
    if not secs:
        raise aci.AciError("no hay nada que enviar")
    cortes = [f"{s.get('title') or s['id']}: {s.pop('cut')}" for s in secs if s.get("cut")]
    origen = _origin(store, art, section_id, secs)
    visible = f"{art['title']} (rev. {art['revision']})"
    limpias = [{**{x: y for x, y in s.items() if x != "sql"}, "source": s.get("source") or B._cut(visible, 200)} for s in secs]      # noqa: SLF001
    lang = art["content"].get("lang", "es")
    if target_id:
        dst = store.get(target_id)
        if dst["type"] != to:
            raise aci.AciError("el destino es de otro tipo")
        st = style or aci.style_of(dst)
        usados = {p["id"] for p in aci._parts(to, dst["content"])}                # noqa: SLF001
        for s in limpias:
            base, n = s["id"][:18], 2
            while s["id"] in usados:
                s["id"], n = f"{base}-{n}", n + 1
            usados.add(s["id"])
        bp = B.parse({"env_type": to, "title": dst["title"] or art["title"], "lang": dst["content"].get("lang", lang), "sections": limpias})
        new = store.patch(target_id, dst["revision"], _append_ops(dst, bp, st), actor=actor)
    else:
        propio = art["type"] in ("slides", "docs", "design", "page") or D.from_content(art["content"].get("theme")) is not None
        st = style or (aci.style_of(art) if propio else D.resolve())
        bp = B.parse({"env_type": to, "title": art["title"] or "·", "lang": lang if re.fullmatch("[a-z]{2}", lang) else "es", "sections": limpias})
        new = aci.assemble(store, bp, st, preset=preset, actor=actor, project_id=art.get("project_id"))
    fila = provenance.read(store, new["id"])
    provenance.write(store, new["id"], {**fila, "sources": [*fila.get("sources", []), origen][-50:]})
    _enlaza(store, art, new["id"], secs)
    return {"id": new["id"], "type": to, "revision": new["revision"], "title": new["title"], "sections": [s.id for s in bp.sections], "origin": origen, "cut": cortes}


def _enlaza(store, art: dict, dst_id: str, secs: list[dict]) -> None:
    """Lo que sale de una hoja o de un panel queda atado a su origen: si allí cambia un número, aquí también. Lo que se llevó recortado no se ata."""
    from app.artifacts import project_sync as S
    if art["type"] not in ("sheet", "data"):
        return
    fuentes = [x for x in S.sources(store, project_id=art.get("project_id")) if x["source"] == art["id"]]
    dst = store.get(dst_id)
    if dst["type"] not in ("slides", "docs"):
        return
    nombres = [h["name"] for h in art["content"].get("sheets") or []]
    partes = {p["id"]: p["value"] for p in aci._parts(dst["type"], dst["content"])}      # noqa: SLF001
    for s in secs:
        if art["type"] == "data":
            ref = next((x["ref"] for x in fuentes if x["ref"] == s["id"]), None)
        else:
            m = re.fullmatch(r"h(\d+)", s["id"])
            ref = next((x["ref"] for x in fuentes if m and int(m[1]) <= len(nombres) and x["ref"].rpartition("!")[0] == nombres[int(m[1]) - 1] and x["label"].endswith(")")), None)
        v = partes.get(s["id"])
        destino = v.get("id") if isinstance(v, dict) and v.get("layout") in ("chart", "table") else next((b.get("id") for b in v if b.get("type") in ("chart", "table")), None) if isinstance(v, list) else None
        if ref and destino:
            try:
                S.link(store, dst_id, destino, art["id"], ref, now=False)         # los datos acaban de salir de ahí: no hace falta otra revisión
            except ValueError:
                continue                                                         # sin atar, pero enviado: la procedencia sigue escrita


def _append_ops(dst: dict, bp: B.Blueprint, st: D.Style) -> list[dict]:
    k, c, lang = dst["type"], dst["content"], bp.lang
    if k == "slides":
        return [{"op": "add", "path": "/slides/-", "value": A.slide_of(s)} for s in bp.sections]
    if k == "docs":
        con_ids = any(b.get("id") for b in c["blocks"])
        return [{"op": "add", "path": "/blocks/-", "value": b if con_ids else {x: y for x, y in b.items() if x != "id"}} for s in bp.sections for b in A.blocks_of(s, lang)]
    if k == "sheet":
        if "sheets" not in c:
            raise aci.AciError("la hoja de destino es de una sola pestaña: ábrela y añade otra antes")
        used = {s["name"].casefold() for s in c["sheets"]}
        return [{"op": "add", "path": "/sheets/-", "value": A.sheet_of(s, A.sheet_name(s.title, used, s.id), lang)} for s in bp.sections]
    if k == "design":
        w, h = (c["artboards"][0]["width"], c["artboards"][0]["height"]) if c["artboards"] else A.size_of(None)
        return [{"op": "add", "path": "/artboards/-", "value": A.board_of(s, st, w, h, lang)} for s in bp.sections]
    if k == "whiteboard":
        x = int(max((n["x"] + n["w"] for n in c["nodes"]), default=-40)) + 100
        ops = []
        for s in bp.sections:
            nn, ee, g, w = A.group_of(s, st, x, 80)
            ops += [{"op": "add", "path": "/groups/-", "value": g}] + [{"op": "add", "path": "/nodes/-", "value": n} for n in nn] + [{"op": "add", "path": "/edges/-", "value": e} for e in ee]
            x += w + 100
        return ops
    html = c["html"]
    corte = html.rfind("</main>")
    corte = len(html) if corte < 0 else corte
    return [{"op": "set", "path": "/html", "value": html[:corte] + "".join(A.html_of(s, st, lang) for s in bp.sections) + html[corte:]}]
