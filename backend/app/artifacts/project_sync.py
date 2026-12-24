"""project_sync.py — gráficos y tablas de una presentación o un documento atados a la hoja o al panel del que salen.

El enlace vive junto al artefacto de destino (`links.json`), no en su contenido: copiarlo o exportarlo no lo arrastra. Al guardar la hoja, o al
actualizar el panel, se rehacen los destinos: el gráfico o la tabla y, en esa misma diapositiva, las cifras que citaban el valor viejo. Cada
cambio es una revisión más, así que se deshace como cualquier otra."""
from __future__ import annotations

import json
import logging
import re
import threading

from app.artifacts import sheet_engine
from app.environments import sheets_engine
from app.data.version_store import atomic_write

log = logging.getLogger("andromeda.artifacts.sync")
MAX_LINKS = 60
_G = threading.Lock()
_DONDE = {"slides": ("slides", "layout"), "docs": ("blocks", "type")}


class SyncError(ValueError):
    pass


# ── enlaces ──
def _file(store, aid: str):
    return store.folder(aid) / "links.json"


def _index_file(store):
    return store.dir / "sync-index.json"


def _json(p, base):
    try:
        v = json.loads(p.read_text(encoding="utf-8"))
        return v if isinstance(v, type(base)) else base
    except (OSError, ValueError):
        return base


def links(store, aid: str) -> list[dict]:
    return _json(_file(store, aid), [])


def _write(store, aid: str, xs: list[dict]) -> None:
    with _G:
        atomic_write(_file(store, aid), json.dumps(xs[-MAX_LINKS:], ensure_ascii=False).encode())
        idx = _json(_index_file(store), {})
        fuentes = {x["source"] for x in xs}
        for s in {*idx, *fuentes}:
            ds = [d for d in idx.get(s, []) if d != aid] + ([aid] if s in fuentes else [])
            if ds:
                idx[s] = ds
            else:
                idx.pop(s, None)
        atomic_write(_index_file(store), json.dumps(idx).encode())


# ── de dónde ──
def _tabla(values: list[list]) -> str | None:
    """El rango de la primera tabla de una pestaña: desde la primera fila con dos textos de cabecera hasta la primera vacía."""
    for i, r in enumerate(values):
        llenas = [j for j, v in enumerate(r) if v not in (None, "")]
        if len(llenas) < 2 or not all(isinstance(r[j], str) for j in llenas) or i + 1 >= len(values):
            continue
        a, b = llenas[0], llenas[0]
        while b + 1 < len(r) and r[b + 1] not in (None, ""):
            b += 1
        f = i + 1
        while f < len(values) and any(v not in (None, "") for v in values[f][a:b + 1]):
            f += 1
        if b > a and f > i + 1:
            return f"{_letra(a + 1)}{i + 1}:{_letra(b + 1)}{f}"
    return None


def _letra(n: int) -> str:
    s = ""
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def sources(store, *, project_id: str | None = None) -> list[dict]:
    """Lo que se puede enlazar: los gráficos y la primera tabla de cada pestaña, y los gráficos calculados de cada panel."""
    out = []
    for m in store.list(project_id):
        if m["type"] not in ("sheet", "data"):
            continue
        art = store.get(m["id"])
        if art["type"] == "data":
            for w in (store.load_data_cache(art["id"]) or {}).get("widgets", []):
                if w.get("rows") and len(w.get("columns") or []) > 1:
                    t = next((x.get("title") for x in art["content"]["widgets"] if x["id"] == w["id"]), "") or w["id"]
                    out.append({"source": art["id"], "ref": w["id"], "label": f"{art['title']} · {t}"})
            continue
        if "sheets" not in art["content"]:
            continue
        ev = sheet_engine.evaluate_book(art["content"])["sheets"]
        for h, v in zip(art["content"]["sheets"], ev, strict=True):
            out += [{"source": art["id"], "ref": f"{h['name']}!{g['range']}", "label": f"{art['title']} · {g.get('title') or h['name']}"} for g in h.get("charts") or []]
            if rg := _tabla(v["values"]):
                out.append({"source": art["id"], "ref": f"{h['name']}!{rg}", "label": f"{art['title']} · {h['name']} ({rg})"})
    return out[:200]


def _filas(store, link: dict) -> list[list]:
    """Cabecera y filas, con los valores de ahora."""
    art = store.get(link["source"])
    if art["type"] == "data":
        w = next((w for w in (store.load_data_cache(art["id"]) or {}).get("widgets", []) if w["id"] == link["ref"]), None)
        if not w or not w.get("rows"):
            raise SyncError("el panel no tiene ese gráfico calculado")
        return [list(w["columns"]), *[list(r) for r in w["rows"]]]
    nombre, _, rango = link["ref"].rpartition("!")
    hojas = art["content"].get("sheets") or []
    i = next((i for i, h in enumerate(hojas) if h["name"] == nombre), None)
    if i is None or not re.fullmatch(r"[A-Z]{1,3}\d+:[A-Z]{1,3}\d+", rango):
        raise SyncError(f"la pestaña «{nombre}» ya no existe")
    v = sheet_engine.evaluate_book(art["content"])["sheets"][i]["values"]
    r1, c1, r2, c2 = sheets_engine.box(rango)
    return [[(v[r][c] if r < len(v) and c < len(v[r]) else "") for c in range(c1 - 1, c2)] for r in range(r1 - 1, r2)]


def _txt(v, lang: str) -> str:
    from app.environments.scene import fmt
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return str("" if v is None else v)[:80]
    return fmt(round(v, 2), lang)


def _num(v) -> float:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else 0.0


def _nuevo(filas: list[list], que: str, viejo: dict, lang: str) -> dict:
    cab, datos = filas[0], [r for r in filas[1:] if any(v not in (None, "") for v in r)]
    if que == "chart":
        nums = [j for j in range(1, len(cab)) if any(isinstance(r[j], (int, float)) and not isinstance(r[j], bool) for r in datos)][:1 if viejo.get("kind") in ("pie", "waterfall") else 5]
        if not nums or not datos:
            raise SyncError("el rango no tiene números que dibujar")
        return {"kind": viejo.get("kind", "bar"), "categories": [str(r[0])[:60] for r in datos[:20]], "series": [{"name": str(cab[j])[:60] or "Serie", "values": [_num(r[j]) for r in datos[:20]]} for j in nums]}
    return {"header": [_txt(v, lang) for v in cab[:8]], "rows": [[_txt(v, lang) for v in r[:8]] for r in datos[:12]]}


def _cifras(viejo: dict, nuevo: dict, que: str, lang: str) -> dict[str, str]:
    """{cifra vieja: cifra nueva} de lo que ha cambiado en su mismo sitio y no es ambiguo. Las de menos de tres dígitos no se tocan: «12» puede ser un mes."""
    if que == "chart":
        pares = [(a, b) for s, z in zip(viejo.get("series") or [], nuevo["series"], strict=False) for a, b in zip(s["values"], z["values"], strict=False)]
        if [str(c) for c in viejo.get("categories") or []] != nuevo["categories"]:
            return {}
        pares = [(_txt(a, lang), _txt(b, lang)) for a, b in pares]
    else:
        if (viejo.get("header") or []) != nuevo["header"] or len(viejo.get("rows") or []) != len(nuevo["rows"]):
            return {}
        pares = [(a, b) for r, z in zip(viejo["rows"], nuevo["rows"], strict=True) for a, b in zip(r, z, strict=False)]
    out: dict[str, str] = {}
    dudosas = set()
    for a, b in pares:
        if len(re.sub(r"\D", "", a)) < 3:
            continue
        if out.get(a, b) != b:
            dudosas.add(a)
        out[a] = b
    return {a: b for a, b in out.items() if a != b and a not in dudosas}


def _cita(v, cambios: dict[str, str]):
    if isinstance(v, str):
        if not cambios:
            return v
        rx = re.compile(r"(?<![\d.,])(?:" + "|".join(sorted(map(re.escape, cambios), key=len, reverse=True)) + r")(?![\d]|[.,]\d)")
        return rx.sub(lambda m: cambios[m.group(0)], v)
    if isinstance(v, list):
        return [_cita(x, cambios) for x in v]
    if isinstance(v, dict):
        return {k: _cita(x, cambios) for k, x in v.items()}
    return v


# ── enlazar, soltar y poner al día ──
def _pieza(art: dict, target: str) -> tuple[int, dict, str]:
    if art["type"] not in _DONDE:
        raise SyncError("solo se enlazan presentaciones y documentos")
    clave, tipo = _DONDE[art["type"]]
    i = next((i for i, x in enumerate(art["content"][clave]) if x.get("id") == target), None)
    if i is None:
        raise SyncError("la pieza enlazada ya no existe")
    x = art["content"][clave][i]
    if x[tipo] not in ("chart", "table"):
        raise SyncError("solo se enlazan gráficos y tablas")
    return i, x, x[tipo]


def link(store, aid: str, target: str | int, source: str, ref: str, *, actor: str = "user", now: bool = True) -> dict:
    """Ata la pieza (id de bloque o de diapositiva; en una presentación vale su número) y la pone al día. Devuelve el artefacto."""
    art = store.get(aid)
    if store.get(source)["type"] not in ("sheet", "data"):
        raise SyncError("el origen tiene que ser una hoja o un panel de datos")
    if isinstance(target, int):
        if art["type"] != "slides" or not 0 <= target < len(art["content"]["slides"]):
            raise SyncError("esa diapositiva no existe")
        sl, usados = art["content"]["slides"][target], {s.get("id") for s in art["content"]["slides"]}
        if not sl.get("id"):
            n = next(f"s{k}" for k in range(1, 9999) if f"s{k}" not in usados)
            art = store.patch(aid, art["revision"], [{"op": "add", "path": f"/slides/{target}/id", "value": n}], actor="system")
        target = art["content"]["slides"][target]["id"]
    _pieza(art, target)
    fila = {"target": target, "source": source, "ref": str(ref)[:200]}
    _filas(store, fila)                                                         # si no se puede leer, no se enlaza
    _write(store, aid, [*[x for x in links(store, aid) if x["target"] != target], fila])
    if now:
        refresh(store, aid, actor=actor)
    return store.get(aid)


def unlink(store, aid: str, target: str) -> None:
    _write(store, aid, [x for x in links(store, aid) if x["target"] != target])


def refresh(store, aid: str, *, source: str | None = None, actor: str = "system") -> dict:
    """Pone al día las piezas enlazadas. {revision, changed, broken}: lo roto se dice y se deja como estaba."""
    art = store.get(aid)
    clave = _DONDE.get(art["type"], ("", ""))[0]
    lang = str(art["content"].get("lang") or "es")[:2]
    ops, rotas, tocadas = [], [], []
    for x in links(store, aid):
        if source and x["source"] != source:
            continue
        try:
            i, pieza, que = _pieza(art, x["target"])
            datos = _filas(store, x)
            en = pieza.get(que) if art["type"] == "slides" or que == "chart" else {"header": pieza.get("header") or [], "rows": pieza.get("rows") or []}
            nuevo = _nuevo(datos, que, en or {}, lang)
        except (SyncError, ValueError) as exc:                                  # incluye NotFound: la hoja está en la papelera
            rotas.append({"target": x["target"], "reason": str(exc)[:200]})
            continue
        if nuevo == {k: (en or {}).get(k) for k in nuevo}:
            continue
        cambios = _cifras(en or {}, nuevo, que, lang)
        if art["type"] == "slides":
            v = {**_cita({k: y for k, y in pieza.items() if k not in ("id", "layout", "image", "image_ref", que)}, cambios), **{k: y for k, y in pieza.items() if k in ("id", "layout", "image", "image_ref")}, que: nuevo}
        else:
            v = {**pieza, **({"chart": nuevo} if que == "chart" else nuevo)}
        ops.append({"op": "set", "path": f"/{clave}/{i}", "value": v})
        tocadas.append(x["target"])
    if ops:
        art = store.patch(aid, art["revision"], ops, actor=actor)
    return {"revision": art["revision"], "changed": tocadas, "broken": rotas}


def on_source(store, source: str) -> list[str]:
    """Ha cambiado una hoja o un panel: se ponen al día los trabajos que lo usan. Nunca impide guardar el origen."""
    hechos = []
    for aid in _json(_index_file(store), {}).get(source, []):
        try:
            if refresh(store, aid, source=source)["changed"]:
                hechos.append(aid)
        except Exception as exc:                                                # noqa: BLE001
            log.warning("no se pudo poner al día %s desde %s: %s", aid, source, exc)
    return hechos
