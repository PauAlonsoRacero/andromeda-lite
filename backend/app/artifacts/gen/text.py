"""text.py — documentos y presentaciones. Un documento nuevo se pide en Markdown; un cambio, como lista de ediciones sobre bloques
numerados, para que lo que no se menciona quede intacto. Las diapositivas salen siempre de un esquema JSON."""
from __future__ import annotations

import copy
import re

from app.artifacts.gen.base import S, Built, GenError, Job, Prompt, Retry, arr, integer, items, obj, one_line, parse_json, plain
from app.artifacts.gen.erase import clear_slide, is_delete
from app.environments import design_system as D
from app.environments.color import contrast

_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
_ENVOLTORIO = re.compile(r"\A\s*```(?:markdown|md)?[ \t]*\n(.*?)\n?```\s*\Z", re.S | re.I)
_FIJOS = ("image", "toc", "footnote", "chart", "callout")         # Markdown no los representa bien: no se reescriben, solo se mueven o borran
_TODO = re.compile(r"\b(traduc\w*|tradu[ïi]\w*|translat\w*|übersetz\w*|reescrib\w*|reescriu\w*|rewrite|réécri\w*|todo el (?:documento|texto)|whole|entero|entire)\b|翻译|重写", re.I)


_AJUSTES = {"hide_title": ("show_title", False), "show_title": ("show_title", True), "hide_cover": ("cover", False), "show_cover": ("cover", True),
            "hide_page_numbers": ("page_numbers", False), "show_page_numbers": ("page_numbers", True)}


# ── Documento ──
def docs_prompt(job: Job) -> Prompt:
    from app.artifacts.kinds import docs as K
    blocks = job.content.get("blocks") or []
    if job.mode == "create":
        guia = ""
        if (esquema := [b["text"] for b in blocks if b.get("type") == "heading" and b.get("text")]):
            guia = "\nSigue esta estructura si encaja: " + " · ".join(esquema[:12]) + "."
        return Prompt("Escribe el documento completo que se pide, listo para usar: con contenido real y concreto, no un esquema ni instrucciones de lo que habría que poner."
                      + guia + "\nFormato: Markdown. Empieza por «# Título». Usa ## y ### para las secciones y, cuando ayuden, listas y tablas. "
                      "Devuelve solo el documento.", 5000)
    if _TODO.search(job.ask) and not is_delete(job.ask) and not any(b.get("type") in _FIJOS for b in blocks):
        job.extra["whole"] = True
        md = K.to_markdown({**job.content, "show_title": False})
        if len(md) > job.limit:
            raise GenError("too_big")
        return Prompt("Reescribe el documento ENTERO como se pide, conservando sus datos y su estructura. Devuelve solo el documento en Markdown.", 6000, data=md)
    lineas = [f"(Título del documento, fuera de los bloques: «{job.content.get('title', '')}», {'a la vista' if job.content.get('show_title', True) else 'oculto'}; portada: {'sí' if job.content.get('cover') else 'no'})"]
    for n, b in enumerate(blocks, 1):
        cuerpo = f"({b['type']}: no se puede reescribir)" if b.get("type") in _FIJOS else K.to_markdown({"title": "", "show_title": False, "blocks": [b]}).strip()
        lineas.append(f"[{n}] {cuerpo or '(vacío)'}")
    texto = "\n".join(lineas)
    if len(texto) > job.limit:
        raise GenError("too_big")
    edit = obj({"action": S(enum=["replace", "insert_after", "delete", "delete_section"]), "n": {"type": "integer"}, "markdown": S()}, ["action", "n"])
    return Prompt("Modifica el documento como se pide. Los bloques van numerados con [n].\n"
                  "Devuelve JSON con `edits`: cada edición tiene `action` (replace, insert_after, delete, o delete_section = el encabezado [n] y todo lo que cuelga de él), "
                  "`n` (número del bloque; 0 con insert_after = al principio) y `markdown` (el texto nuevo COMPLETO de ese bloque, sin el número). Toca solo los bloques necesarios. "
                  "Para borrar usa delete o delete_section; nunca dejes el bloque vacío ni escribas que se ha borrado.\n"
                  "`document`: solo si se pide, cambios fuera de los bloques: " + ", ".join(_AJUSTES) + ".\n"
                  "Ejemplo: {\"edits\":[{\"action\":\"insert_after\",\"n\":2,\"markdown\":\"## Plazos\\n\\nLa entrega es en mayo.\"}]}",
                  5000, obj({"edits": arr(edit, 0, 60), "document": arr(S(enum=list(_AJUSTES)), 0, 4)}, ["edits"]), texto)


def _citas(md: str) -> str:
    """El documento no tiene bloque de cita: «> texto» pasa a párrafo en cursiva en vez de enseñar el «>»."""
    out: list[str] = []
    cita: list[str] = []
    codigo = False

    def cierra() -> None:
        txt = " ".join(x for x in cita if x).replace("*", "")
        if txt:
            out.extend(["", f"*{txt}*", ""])
        cita.clear()

    for ln in md.split("\n"):
        if ln.lstrip().startswith("```"):
            codigo = not codigo
        if not codigo and (m := re.match(r"\s{0,3}>\s?(.*)", ln)):
            cita.append(m.group(1).lstrip("> ").strip())
            continue
        cierra()
        out.append(ln)
    cierra()
    return "\n".join(out)


def _bloques(md: str) -> list[dict]:
    from app.docspec.pipeline import from_markdown
    if not str(md or "").strip():
        return []
    return [b for b in from_markdown.to_docspec(_citas(str(md)), "x")["blocks"] if b.get("type") != "paragraph" or b.get("text", "").strip()]


def docs_build(job: Job, text: str, truncated: bool) -> Built:
    c = job.content
    blocks = list(c.get("blocks") or [])
    if job.mode == "create" or job.extra.get("whole"):
        m = _ENVOLTORIO.match(text or "")
        nuevos = _bloques(m.group(1) if m else text)
        while nuevos and nuevos[-1]["type"] == "page_break":
            nuevos.pop()
        if sum(len(str(b.get("text") or b.get("items") or b.get("rows") or "")) for b in nuevos) < 20:
            raise Retry("El documento está vacío. Escríbelo completo en Markdown, empezando por «# Título».")
        titulo = next((one_line(b["text"], 120) for b in nuevos if b["type"] == "heading"), "")
        nuevo = {**c, "blocks": nuevos}
        if job.mode == "create":
            from app.artifacts.gen.deep import theme
            nuevo["theme"] = theme(job, None)
        if job.mode == "create" and titulo:
            nuevo["title"], nuevo["show_title"] = titulo, False             # el título ya es el primer encabezado
        return Built(nuevo, title=titulo, counts={"blocks": len(nuevos)}, notes=[{"code": "truncated"}] if truncated else [])
    tras: dict[int, list[dict]] = {}
    fuera: set[int] = set()
    cambia: dict[int, list[dict]] = {}
    d = parse_json(text)
    ajustes = dict(_AJUSTES[x] for x in d.get("document") or [] if isinstance(x, str) and x in _AJUSTES)
    for e in items(d, "edits"):
        n, accion, nb = integer(e.get("n")), e.get("action"), _bloques(re.sub(r"\A\s*\[\d+\]\s*", "", str(e.get("markdown") or "")))
        if n is None or not 0 <= n <= len(blocks):
            raise Retry(f"No existe el bloque {e.get('n')}: hay del 1 al {len(blocks)}.")
        if accion == "delete" and n:
            fuera.add(n)
        elif accion == "delete_section" and n:
            nivel = blocks[n - 1].get("level", 1) if blocks[n - 1].get("type") == "heading" else 9
            fin = next((j for j in range(n, len(blocks)) if blocks[j].get("type") == "heading" and blocks[j].get("level", 1) <= nivel), len(blocks)) if nivel < 9 else n
            fuera |= set(range(n, fin + 1))
        elif accion == "replace" and n and not nb and blocks[n - 1].get("type") not in _FIJOS:
            fuera.add(n)                                                # reescribirlo en blanco es borrarlo
        elif accion == "replace" and n and nb:
            if blocks[n - 1].get("type") in _FIJOS:
                raise Retry(f"El bloque {n} no se puede reescribir; usa insert_after o delete.")
            cambia[n] = nb
        elif nb:
            tras.setdefault(n, []).extend(nb)
    out, tocados = list(tras.get(0, [])), len(fuera) + len(cambia) + sum(map(len, tras.values()))
    for n, b in enumerate(blocks, 1):
        if n in cambia:
            primero = cambia[n][0]
            out.append({**primero, "id": b["id"]} if b.get("id") and primero.get("type") == b.get("type") else primero)
            out.extend(cambia[n][1:])
        elif n not in fuera and not (n in tras and b.get("type") == "paragraph" and not b.get("text", "").strip()):
            out.append(b)
        out.extend(tras.get(n, []))
    out = out or [{"type": "paragraph", "text": ""}]
    ajustes = {k: v for k, v in ajustes.items() if bool(c.get(k, k == "show_title")) != v}
    if out == blocks and not ajustes:
        raise Retry("No has cambiado nada. Aplica lo que se pide con al menos una edición.")
    return Built({**c, **ajustes, "blocks": out}, counts={"blocks": tocados + len(ajustes)})


# ── Presentación ──
_LAYOUTS = ["title", "section", "agenda", "bullets", "cards", "two_columns", "kpi", "timeline", "table", "chart", "quote"]
_BORRABLES = ["title", "subtitle", "bullets", "left_title", "left", "right_title", "right", "cards", "table", "chart", "kpis", "steps", "quote", "author", "notes", "image", "source"]
_STR = S()
_SLIDE = obj({"layout": S(enum=_LAYOUTS), "title": _STR, "subtitle": _STR, "bullets": arr(_STR, 0, 6), "left_title": _STR, "left": arr(_STR, 0, 5), "right_title": _STR, "right": arr(_STR, 0, 5),
              "cards": arr(obj({"title": _STR, "text": _STR}), 3, 6),
              "table": obj({"header": arr(_STR, 1, 5), "rows": arr(arr(_STR, 1, 5), 1, 7)}),
              "chart": obj({"kind": S(enum=["bar", "line", "pie", "waterfall"]), "categories": arr(_STR, 2, 10),
                            "series": arr(obj({"name": _STR, "values": arr({"type": "number"}, 2, 10)}), 1, 3)}),
              "kpis": arr(obj({"value": _STR, "label": _STR, "delta": _STR}, ["value", "label"]), 2, 3),
              "steps": arr(obj({"when": _STR, "title": _STR, "text": _STR}, ["title"]), 2, 6),
              "quote": _STR, "author": _STR, "notes": _STR}, ["layout", "title"])
_COLORES = obj({"primary": _STR, "background": _STR, "text": _STR})
_GUIA = ("Diseños: `title` (portada: title y subtitle), `section` (separador: title y subtitle), `agenda` (title y de 3 a 7 bullets: el índice), `bullets` (title y de 3 a 5 bullets), "
         "`cards` (title y de 3 a 6 cards {title, text}: ideas del mismo rango), `two_columns` (title, left_title, left, right_title y right), "
         "`kpi` (title y 3 kpis {value, label, delta}: solo cifras que tengas), `timeline` (title y de 3 a 6 steps {when, title, text}), "
         "`table` (title y table), `chart` (title y chart, solo con cifras reales o de ejemplo señaladas como tales), `quote` (title, quote y author). "
         "Títulos de menos de 60 caracteres que digan la idea; cada bullet, una frase corta y concreta de menos de 110. `notes`: lo que diría quien presenta. "
         "Texto sin Markdown.")


def requested(job: Job) -> int | None:
    from app.artifacts.tools import requested_slide_count
    n = requested_slide_count(job.ask)
    if n is None and (m := re.search(r"\b(\d{1,2})\s*(?:diapositiv\w*|slides?|folien|transparencias|láminas)\b|(\d{1,2})\s*(?:张|页)", job.ask, re.I)):
        n = int(m.group(1) or m.group(2))
    return min(n, 30) if n else None


def slides_prompt(job: Job) -> Prompt:
    sl = job.content.get("slides") or []
    if job.mode == "create":
        n = requested(job)
        esquema = " · ".join(s.get("title", "") for s in sl if s.get("title")) if len(sl) > 1 else ""
        return Prompt("Crea la presentación completa que se pide" + (f", con EXACTAMENTE {n} diapositivas contando la portada" if n else ", con entre 6 y 9 diapositivas") + ".\n" + _GUIA
                      + "\nEmpieza por la portada (`title`), varía los diseños y cierra con los siguientes pasos o la conclusión."
                      + (f"\nSigue esta estructura si encaja: {esquema}." if esquema else "") + "\n`theme`, el que mejor le vaya al asunto: " + "; ".join(f"{t['id']} ({t['description']})" for t in D.catalog()) + "\nDevuelve JSON: {title, theme, slides}.", 6000,
                      obj({"title": _STR, "theme": S(enum=list(D.THEME_IDS)), "slides": arr(_SLIDE, n or 5, n or 12)}))
    lineas = [f"[{i}] " + _resumen(s) for i, s in enumerate(sl, 1)]
    tema = job.content.get("theme") or {}
    datos = f"Tema: {tema}\n" + "\n".join(lineas)
    if len(datos) > job.limit:
        raise GenError("too_big")
    edit = obj({"action": S(enum=["replace", "insert_after", "delete", "move", "clear"]), "n": {"type": "integer"}, "to": {"type": "integer"},
                "fields": arr(S(enum=_BORRABLES), 0, 6), "slide": _SLIDE}, ["action", "n"])
    return Prompt("Modifica la presentación como se pide. Las diapositivas van numeradas con [n].\n" + _GUIA
                  + "\nDevuelve JSON con `edits`: `action` (replace, insert_after, delete o move), `n` (número; 0 con insert_after = al principio), `slide` (la diapositiva COMPLETA, "
                    "con lo que cambia y lo que no) y `to` (posición final, solo en move). Para QUITAR partes de una diapositiva sin borrarla usa `clear` con `fields` (" + ", ".join(_BORRABLES) + "). Toca solo las necesarias. "
                    "Si se piden colores, añade `colors` {primary, background, text} en #rrggbb con buen contraste.", 5000,
                  obj({"edits": arr(edit, 0, 40), "colors": _COLORES}, ["edits"]), datos)


def _resumen(s: dict) -> str:
    import json
    return json.dumps({k: ("(imagen)" if k in ("image", "image_ref") else v) for k, v in s.items()}, ensure_ascii=False)


def _lista(v, hi: int, n: int) -> list[str]:
    v = v.splitlines() if isinstance(v, str) else v
    return [t for t in (plain(x, n) for x in (v if isinstance(v, list) else [])) if t][:hi]


def _fichas(v, campos: dict[str, int], hacen_falta: tuple[str, ...], hi: int) -> list[dict]:
    out = [{k: one_line(x[k], n) for k, n in campos.items() if one_line(x.get(k) or "", n)} for x in (v if isinstance(v, list) else []) if isinstance(x, dict)]
    return [x for x in out if all(x.get(k) for k in hacen_falta)][:hi]


def _sin_eco(d: dict) -> dict:
    """Los modelos pequeños repiten el rótulo dentro del texto: «Hoy» como primer punto de la columna «Hoy», o «Marzo: se firma» en el paso de marzo."""
    igual = lambda a, b: bool(b) and re.sub(r"\W+", "", str(a)).casefold() == re.sub(r"\W+", "", str(b)).casefold()      # noqa: E731
    d = dict(d)
    for k in ("left", "right"):
        if isinstance(d.get(k), list) and len(d[k]) > 1:
            d[k] = [x for x in d[k] if not igual(x, d.get(k + "_title"))]
    for k, claves in (("steps", ("when", "title")), ("cards", ("title",)), ("kpis", ("value",))):
        if isinstance(d.get(k), list):
            fs = []
            for f in d[k]:
                if isinstance(f, dict) and isinstance(f.get("text"), str):
                    f = dict(f)
                    for c in claves:
                        a, dos, b = f["text"].partition(":")
                        if dos and b.strip() and igual(a, f.get(c)):
                            f["text"] = b.strip()[:1].upper() + b.strip()[1:]
                fs.append(f)
            d[k] = fs
    return d


def slide(d: dict, vieja: dict | None = None) -> dict:
    """Diapositiva válida a partir de lo que dio el modelo: solo los campos de su diseño; si le falta lo esencial, el diseño que sí puede llevar."""
    lay = d.get("layout") if d.get("layout") in _LAYOUTS else "bullets"
    out: dict = {"layout": lay, "title": plain(d.get("title"), 120)}
    d = _sin_eco(d)
    sub, puntos = plain(d.get("subtitle"), 200), _lista(d.get("bullets"), 8, 160)
    izq, der = _lista(d.get("left"), 6, 140), _lista(d.get("right"), 6, 140)
    t, ch = d.get("table") if isinstance(d.get("table"), dict) else {}, d.get("chart") if isinstance(d.get("chart"), dict) else {}
    cab = [one_line(x, 80) for x in t.get("header") or []][:8]
    filas = [[one_line(x, 80) for x in r][:len(cab) or 8] for r in t.get("rows") or [] if isinstance(r, list)][:12]
    cats = [one_line(x, 60) for x in ch.get("categories") or []][:20]
    series = [{"name": one_line(s.get("name") or "Serie", 60), "values": [v for v in s.get("values") or [] if isinstance(v, (int, float)) and not isinstance(v, bool)][:len(cats)]}
              for s in items(ch, "series")][:5]
    series = [{**s, "values": s["values"] + [0] * (len(cats) - len(s["values"]))} for s in series if s["values"]]
    cita = one_line(d.get("quote"), 300)
    if lay == "two_columns" and izq and der:
        out |= {"left": izq, "right": der} | {k: v for k in ("left_title", "right_title") if (v := plain(d.get(k), 60))}
    elif lay == "cards" and len(fichas := _fichas(d.get("cards"), {"title": 60, "text": 160, "icon": 20}, ("title",), 6)) > 1:
        out["cards"] = fichas
    elif lay == "agenda" and len(puntos) > 1:
        out["bullets"] = puntos
    elif lay == "table" and cab and filas:
        out["table"] = {"header": cab, "rows": [r + [""] * (len(cab) - len(r)) for r in filas]}
    elif lay == "chart" and cats and series:
        out["chart"] = {"kind": ch.get("kind") if ch.get("kind") in ("bar", "line", "pie", "waterfall") else "bar", "categories": cats, "series": series}
    elif lay == "quote" and cita:
        out["quote"] = cita
        if autor := one_line(d.get("author"), 80):
            out["author"] = autor
    elif lay == "kpi" and (cifras := _fichas(d.get("kpis"), {"value": 24, "label": 80, "delta": 40}, ("value", "label"), 3)):
        out["kpis"] = cifras
    elif lay == "timeline" and (pasos := _fichas(d.get("steps"), {"when": 30, "title": 80, "text": 160}, ("title",), 6)):
        out["steps"] = pasos
    elif lay in ("title", "section") and not puntos:
        if sub:
            out["subtitle"] = sub
    elif (puntos := puntos or izq + der or ([sub] if sub else [])):
        out["layout"], out["bullets"] = "bullets", puntos[:8]
    else:
        out["layout"] = "section"
    for k in ("image", "image_ref"):                                # la imagen que puso la persona no se pierde al reescribir el texto
        if vieja and k in vieja:
            out[k] = vieja[k]
            if vieja.get("layout") == "image" and lay not in ("two_columns", "table", "chart", "quote"):
                out["layout"] = "image"
    notas = str(d.get("notes") or (vieja or {}).get("notes") or "").strip()[:2000]
    if notas:
        out["notes"] = notas
    if vieja and vieja.get("id"):
        out["id"] = vieja["id"]
    fuente = one_line(d.get("source") if "source" in d else (vieja or {}).get("source"), 200)
    if fuente:
        out["source"] = fuente
    if not out["title"] and (vieja is None or vieja.get("title")):
        out["title"] = plain((vieja or {}).get("title"), 120) or ("·" if vieja is None else "")
    return out


_SISTEMA = {"claro": "ocean_brief", "oscuro": "executive_dark", "sobrio": "tech_slate"}


def _tema(nombre) -> dict:
    """Estilo de una presentación nueva: uno de los temas de Andromeda, guardado por valor. `master` es el del editor clásico."""
    if nombre in D.THEME_IDS:
        return {**D.to_content(D.resolve(nombre)), "master": "plain"}
    n = nombre if nombre in _SISTEMA else "claro"
    return {**D.to_content(D.resolve(_SISTEMA[n])), "master": n}


def slides_build(job: Job, text: str, truncated: bool) -> Built:
    d, c = parse_json(text), job.content
    if job.mode == "create":
        sl = [slide(s) for s in items(d, "slides")][:60]
        n = requested(job)
        if not sl or (n and len(sl) < n and not job.final):
            raise Retry(f"Has devuelto {len(sl)} diapositivas" + (f" y se pidieron {n}." if n else ".") + " Devuelve la presentación completa.")
        if len(sl) > 1 and sl[0]["layout"] in ("section", "bullets") and "bullets" not in sl[0]:
            sl[0]["layout"] = "title"
        titulo = plain(d.get("title"), 200) or sl[0]["title"]
        tema = c.get("theme") if job.extra.get("keep_theme") and c.get("theme") else _tema(d.get("theme"))
        return Built({**c, "title": titulo, "theme": tema, "slides": sl}, title=titulo, counts={"slides": len(sl)})
    marcas: list[list] = [[i, copy.deepcopy(s)] for i, s in enumerate(c.get("slides") or [], 1)]
    pos = {i: i for i, _ in marcas}
    total, tocadas = len(marcas), 0

    def donde(i: int) -> int:
        k = next((k for k, m in enumerate(marcas) if m[0] == pos.get(i)), None)
        if k is None:
            raise Retry(f"No existe la diapositiva {i}: hay {total}.")
        return k
    ultima: dict[int, int] = {}
    for e in items(d, "edits"):
        n, accion, s = integer(e.get("n")), e.get("action"), e.get("slide")
        if n is None or not 0 <= n <= total:
            raise Retry(f"No existe la diapositiva {e.get('n')}: hay {total}.")
        if accion == "delete" and n:
            del marcas[donde(n)]
        elif accion == "move" and n and (a := integer(e.get("to"))):
            marcas.insert(max(0, min(a, total) - 1), marcas.pop(donde(n)))
        elif accion == "clear" and n:
            k = donde(n)
            campos = [x for x in e.get("fields") or [] if x in _BORRABLES]
            marcas[k][1] = clear_slide(marcas[k][1], (*campos, *(("image_ref",) if "image" in campos else ())))
        elif accion == "replace" and n and isinstance(s, dict):
            k = donde(n)
            marcas[k][1] = slide(s, marcas[k][1])
        elif isinstance(s, dict):
            k = donde(n) + 1 if n else 0
            marcas.insert(k + ultima.get(n, 0), [None, slide(s)])
            ultima[n] = ultima.get(n, 0) + 1
        else:
            raise Retry("A una edición le falta `slide` con la diapositiva completa.")
        tocadas += 1
    nuevo = {**c, "slides": [m[1] for m in marcas]}
    col = d.get("colors") if isinstance(d.get("colors"), dict) else {}
    if (col := {k: v for k, v in col.items() if k in ("primary", "background", "text") and _HEX.match(str(v))}) and _se_lee({**(c.get("theme") or {}), **col}):
        viejo = c.get("theme") or {}
        st = D.from_content(viejo)                                  # con tema, el resto de colores se recalcula para que todo se siga leyendo
        nuevo["theme"] = {**viejo, **(D.to_content(D.resolve(st.theme, tokens={**{k: v for k, v in viejo.items() if k in D.COLORS}, **col})) if st else col)}
    if not nuevo["slides"]:
        raise Retry("La presentación no puede quedarse sin diapositivas.")
    if nuevo == c:
        raise Retry("No has cambiado nada. Aplica lo que se pide con al menos una edición.")
    return Built(nuevo, counts={"slides": tocadas or total})


def _se_lee(t: dict) -> bool:
    return contrast(t.get("text", "#1F2937"), t.get("background", "#FFFFFF")) >= 3.5
