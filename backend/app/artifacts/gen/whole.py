"""whole.py — cambiar TODO un artefacto de una vez (tono, idioma, nivel o paleta). `environments/whole_project_editor` decide qué textos salen y
comprueba los que vuelven; aquí se habla con el modelo, por tandas, y se enseña cada parte según llega. Se guarda en una sola revisión."""
from __future__ import annotations

import json

from app.artifacts.gen.base import Built, GenError, Job, Retry, data_block, parse_json
from app.environments import design_system as D
from app.environments import whole_project_editor as W
from app.environments.color import contrast, mix

MAX_LEFT = 0.2                                        # con más de un quinto sin cambiar, el resultado sería una mezcla: no se guarda


def detect(job: Job) -> W.Change | None:
    """El cambio global que se pide, o None. Con algo seleccionado o archivos adjuntos manda eso, salvo que se diga «todo»."""
    from app.artifacts.gen import is_blank
    if is_blank(job.kind, job.content) or job.context:
        return None
    ch = W.detect(job.ask, D.catalog())
    if ch is None or (job.selection and not W._w(W._TODO, job.ask)):              # noqa: SLF001
        return None
    return ch


# ── paleta: sin modelo ──
def style(content: dict, p: dict) -> D.Style:
    """El estilo que se pide: tema por su nombre, claro u oscuro, y el color principal ajustado hasta que se lea sobre el fondo."""
    temas = {t["id"]: t["dark"] for t in D.catalog()}
    actual = (content.get("theme") or {}).get("system")
    t = p.get("theme") or (actual if actual in temas and p.get("dark", temas[actual]) == temas[actual] else "executive_dark" if p.get("dark") else "ocean_brief")
    st = D.resolve(t)
    if not p.get("primary"):
        return st
    color, hacia = p["primary"], "#ffffff" if st.dark else "#000000"
    for paso in range(12):
        c = mix(color, hacia, paso * 0.07)
        if contrast(c, st.colors["background"]) >= 4.5 and contrast(c, st.colors["surface"]) >= 4.5:
            break
    return D.resolve(t, tokens={"primary": c, "accent": mix(c, st.colors["text"], 0.35)})


async def _elige(job: Job, call) -> dict:
    """«Cambia la paleta» sin decir a cuál: lo elige el modelo entre los temas de la app."""
    actual = (job.content.get("theme") or {}).get("system")
    ids = [t["id"] for t in D.catalog() if t["id"] != actual]
    r = await call([{"role": "user", "content": "Elige el tema que mejor cumple esta petición: " + job.ask + "\n" + "\n".join(f"- {t['id']}: {t['description']}" for t in D.catalog() if t["id"] != actual)
                     + "\nDevuelve JSON {theme}."}], 60, {"type": "object", "properties": {"theme": {"type": "string", "enum": ids}}, "required": ["theme"]}, 0.2)
    try:
        t = parse_json(r["text"]).get("theme")
    except Retry:
        t = ""
    return {"theme": t if t in ids else ids[0]}


# ── textos: por tandas ──
def _anuncia(kind: str, content: dict, i: int, hechas: int, total: int, emit) -> None:
    if kind == "slides":
        from app.artifacts import slide_view
        from app.environments.layers import svg_from_board
        s = content["slides"][i]
        try:
            svg = svg_from_board(slide_view.one({**content, "slides": [s]}, None, i, sum(x["layout"] == "section" for x in content["slides"][:i + 1])).board)
        except (ValueError, KeyError):
            svg = ""
        emit({"type": "artifact.section_ready", "kind": kind, "n": i + 1, "done": hechas, "total": total, "title": s.get("title", ""), "svg": svg})
    else:
        emit({"type": "artifact.section_ready", "kind": "", "n": hechas, "done": hechas, "total": total, "title": ""})


async def rewrite(job: Job, ch: W.Change, call, phase, emit) -> tuple[dict, int, int]:
    """(contenido, textos cambiados, textos que se han quedado como estaban)."""
    from app.artifacts.gen import _system
    kind, items = job.kind, W.texts(job.kind, job.content)
    if not items:
        raise GenError("no_result", "no hay textos que cambiar")
    tandas = W.batches(items)
    nuevos: dict[tuple, str] = {}
    memoria: list[tuple[str, str]] = []
    faltan: list[tuple[W.Text, str]] = []
    secciones = sorted({t.section for t in items})
    quedan = {s: sum(t.section == s for t in items) for s in secciones}

    async def pide(tanda: list[W.Text], aviso: str = "") -> tuple[dict, list]:
        datos = json.dumps({f"t{i}": t.text for i, t in enumerate(tanda, 1)}, ensure_ascii=False)
        msgs = [{"role": "system", "content": _system()}, {"role": "user", "content": W.order(ch, len(tanda), memoria) + aviso + "\n" + data_block(datos)}]
        r = await call(msgs, min(7000, 400 + len(datos)), W.schema(len(tanda)), 0.3)
        try:
            return W.check_batch(tanda, parse_json(r["text"]), ch)
        except Retry as exc:
            return {}, [(t, str(exc)) for t in tanda]
    for tanda in tandas:
        phase("writing", 1)
        buenos, malos = await pide(tanda)
        if malos:                                                     # lo que ha fallado se pide otra vez, solo y con el motivo
            phase("fixing", 2)
            otra, malos = await pide([t for t, _ in malos], "\nEn el intento anterior: " + "; ".join(dict.fromkeys(w for _, w in malos[:6])) + ".")
            buenos |= otra
        faltan += malos
        nuevos |= buenos
        memoria = (memoria + [(t.text[:80], buenos[t.path][:80]) for t in tanda if t.path in buenos and len(t.text) < 70])[-10:]
        parcial = W.apply(kind, job.content, nuevos, lang=ch.lang)
        for t in tanda:
            quedan[t.section] -= 1
        for s in [s for s in dict.fromkeys(t.section for t in tanda) if quedan[s] <= 0]:
            _anuncia(kind, parcial, s, sum(v <= 0 for v in quedan.values()), len(secciones), emit)
    if len(faltan) > max(1, len(items) * MAX_LEFT):
        raise GenError("no_result", faltan[0][1])
    return W.apply(kind, job.content, nuevos, lang=ch.lang), len(nuevos), len(faltan)


def _ajusta(kind: str, viejo: dict, nuevo: dict) -> tuple[dict, int]:
    """Si algún texto no cabe en su hueco (los campos tienen un máximo), vuelve a como estaba: el resto del cambio no se pierde."""
    from app.artifacts import kinds as _kinds
    try:
        return _kinds.get(kind).validate(nuevo), 0
    except ValueError:
        antes, devueltos, limpio = {t.path: t.text for t in W.texts(kind, viejo)}, 0, nuevo
        for t in sorted(W.texts(kind, nuevo), key=lambda t: -len(t.text) / max(1, len(antes.get(t.path, "")))):
            if t.path not in antes or antes[t.path] == t.text:
                continue
            limpio, devueltos = W.apply(kind, limpio, {t.path: antes[t.path]}), devueltos + 1
            try:
                return _kinds.get(kind).validate(limpio), devueltos
            except ValueError:
                continue
        raise GenError("no_result", "los textos no caben en su sitio") from None


def _indice(kind: str, viejo: dict, nuevo: dict) -> dict:
    """Un índice que repetía los títulos los sigue repitiendo: el modelo pudo escribir lo mismo de dos maneras."""
    if kind != "slides":
        return nuevo
    pares = {a["title"]: b["title"] for a, b in zip(viejo["slides"], nuevo["slides"], strict=True)}
    return {**nuevo, "slides": [{**b, "bullets": [pares.get(x, y) for x, y in zip(a["bullets"], b["bullets"], strict=True)]} if b["layout"] == "agenda" and b.get("bullets") else b
                                for a, b in zip(viejo["slides"], nuevo["slides"], strict=True)]}


async def run(job: Job, ch: W.Change, call, phase, emit) -> Built:
    content, notas, counts = job.content, [], {}
    if ch.rewrites:
        content, n, faltan = await rewrite(job, ch, call, phase, emit)
        content = _indice(job.kind, job.content, content)
        content, devueltos = _ajusta(job.kind, job.content, content)
        if not W.same_shape({**job.content, "lang": ""}, {**content, "lang": ""}):
            raise GenError("no_result", "la estructura ha cambiado")
        if content == job.content:
            raise GenError("no_result", "")
        counts = {"texts": n - devueltos}
        if faltan + devueltos:
            notas.append({"code": "whole_left", "n": faltan + devueltos})
        if job.kind == "design":
            from app.environments.layers import svg_from_board
            content = {**content, "artboards": [{**b, "source": svg_from_board(b)} if b.get("layers") and b.get("source") else b for b in content["artboards"]]}
    if "palette" in ch.axes:
        from app.artifacts import aci
        phase("applying", 1)
        p = ch.palette or await _elige(job, call)
        try:
            content = aci.restyle_content(job.kind, {"type": job.kind, "content": content}, style(job.content, p))
        except ValueError as exc:
            if not ch.rewrites:
                raise GenError("no_result", str(exc)) from exc
        counts = counts or {"restyled": 1}
    return Built(content, counts=counts, notes=notas)
