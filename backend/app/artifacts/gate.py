"""gate.py — el control por el que pasa todo lo que se crea o se cambia en un entorno, ANTES de guardarlo.

Antes la revisión visual existía, pero solo corría si la persona pulsaba «Revisar»: la generación guardaba directamente lo que decía el
modelo. Ahora el orden es fijo: construir → dibujar cada página → medir (textos cortados, solapes, contraste, densidad, rellenos sin rellenar,
fórmulas rotas) → corregir SOLO la parte que falla → volver a dibujar, dos vueltas como mucho → guardar. Una corrección que no mejora la nota se
descarta. Si hay un modelo que ve imágenes, mira además la hoja de contactos y señala qué vistas repasar.

`run` devuelve el contenido final y el sello {pages, fixed, score, ok, left}: es lo que enseña la interfaz."""
from __future__ import annotations

import asyncio
import copy
import json
import re
from collections.abc import Awaitable, Callable

from app.artifacts import gen, visual
from app.artifacts import kinds as _kinds
from app.artifacts.gen import base, deep
from app.artifacts.gen import text as T
from app.artifacts.gen.base import GenError, Job, Retry, arr, items, obj, parse_json
from app.environments import consistency_linter as L
from app.environments import density_guard

Call = Callable[..., Awaitable[dict]]
ROUNDS = 2
MAX_FIXES = 6                                            # partes que se corrigen por vuelta: más que eso es un problema del encargo, no un defecto
_AVISOS = {"too_much_text", "crowded", "cross_reference", "currency", "critique"}      # avisos que también merecen corrección
_PLANTILLA = re.compile(r"(?<!\w)(?:plantill\w*|modelo de|formulari\w*|template|form|vorlage|formular|mod[èe]le|to-?do)(?!\w)|模板|表格", re.I)
_LISTAS = {"slides": "slides", "docs": "blocks", "sheet": "sheets", "design": "artboards", "whiteboard": "nodes", "data": "widgets"}


def tidy(kind: str, content: dict, *, created: bool) -> dict:
    """Lo que se arregla sin modelo y sin dudar: el índice dice los títulos que hay (en lo recién creado, sin las marcas «1/2»)."""
    if kind == "slides":
        sl = content["slides"]
        if any(f["code"] == "agenda" for f in L.lint(kind, {**content, "slides": sl})) or created:
            sl = [{**s, "bullets": pts} if s["layout"] == "agenda" and len(pts := deep.agenda_points(sl)) > 1 else s for s in sl]
        return {**content, "slides": sl}
    return content


def _parte(kind: str, donde: str) -> int | None:
    m = re.fullmatch(r"\w+/(\d+)", donde)
    return int(m.group(1)) if m and _LISTAS.get(kind) else None


def inspect(store, art: dict, content: dict, *, before: dict | None = None, ask: str = "") -> dict:
    """{score, pages, image, problems: {parte: [hallazgo]}}. Con `before`, solo cuentan las partes que cambian: no se toca lo que la persona ya tenía."""
    kind = art["type"]
    cand = {**art, "content": content}
    try:
        vistas = visual.views(store, cand)
        r = visual.summary(cand, vistas)
    except Exception as exc:                             # noqa: BLE001 — sin con qué dibujar (falta un complemento) se mide lo que se pueda y se dice
        vistas, r = [], {"score": None, "ok": False, "image": False, "sections": [], "error": str(exc)[:200]}
    clave, problemas = _LISTAS.get(kind), {}
    viejas = [json.dumps(x, sort_keys=True, ensure_ascii=False) for x in (before or {}).get(clave) or []] if clave else []
    toca = lambda i: before is None or not clave or i is None or json.dumps(content[clave][i], sort_keys=True, ensure_ascii=False) not in viejas      # noqa: E731
    for i, v in enumerate(r["sections"]):
        parte = i if kind in ("slides", "design", "data", "sheet") else None                # en un documento se mide la página, no el bloque
        if not toca(parte):
            continue
        fs = [{"code": f["rule"], "message": f["message"] + (f" (texto: «{f['text']}»)" if f.get("text") and f["text"] not in f["message"] else ""), "severity": f["severity"]} for f in v["findings"]]
        if fs:
            problemas.setdefault(parte, []).extend(fs)
    previos = (ask + " " + " ".join(t for _, t in L.texts(kind, before))) if before else ask
    for f in L.lint(kind, content):
        i = _parte(kind, f["where"])
        if f["code"] == "placeholder" and (f["text"] in previos or _PLANTILLA.search(ask)):       # lo pidió así, o ya estaba
            continue
        if kind == "slides" and i is not None and content["slides"][i]["layout"] == "agenda" and any(f.get("text") and f["text"] in x["title"] for k, x in enumerate(content["slides"]) if k != i):
            continue                                                            # el índice copia ese título: se arregla allí
        if toca(i):
            problemas.setdefault(i, []).append({"code": f["code"], "message": f["message"], "severity": "error" if f["blocking"] else "warn", "blocking": f["blocking"], "text": f.get("text", "")})
    return {"score": r["score"], "pages": len(r["sections"]), "image": bool(r["image"] and vistas), "problems": problemas, "views": vistas, "error": r.get("error", "")}


def _graves(fs: list[dict]) -> list[dict]:
    return [f for f in fs if f["severity"] == "error" or f["code"] in _AVISOS]


def _nota(r: dict) -> tuple:
    """Para comparar dos versiones: primero que no quede nada bloqueante, luego menos defectos graves, luego la nota."""
    fs = [f for x in r["problems"].values() for f in x]
    return (-sum(bool(f.get("blocking")) for f in fs), -len(_graves(fs)), r["score"] or 0)


# ── corregir solo lo que falla ──
def _lista(fs: list[dict]) -> str:
    return "\n".join("- " + f["message"] for f in fs[:6])


async def _pide(call: Call, orden: str, datos: str, tokens: int, schema: dict | None, construye):
    msgs = [{"role": "system", "content": gen._system()}, {"role": "user", "content": orden + "\n\n" + base.data_block(datos)}]      # noqa: SLF001
    r = await call(msgs, tokens, schema, 0.2)
    return construye(r["text"])


async def _slide(call: Call | None, s: dict, fs: list[dict]) -> dict:
    lay = s["layout"]
    if call is not None and lay in deep._ESQ:                                   # noqa: SLF001
        plano = {**{k: v for k, v in s.items() if k not in ("image", "image_ref", "id", "layout", "table", "chart")}, **(s.get("table") or {}), **(s.get("chart") or {})}

        def hecho(t: str) -> dict:
            d = parse_json(t)
            if lay == "table":
                d["table"] = {"header": d.get("header"), "rows": d.get("rows")}
            elif lay == "chart":
                d["chart"] = {q: d.get(q) for q in ("kind", "categories", "series")}
            n = T.slide({**d, "layout": lay}, s)
            if n["layout"] != lay:
                raise Retry("vacía")
            return n
        try:
            return await _pide(call, "Corrige SOLO estos problemas de la diapositiva. No cambies las cifras, los nombres ni el sentido; si sobra texto, resúmelo y deja el detalle en `notes`; si falta un dato, escribe la frase sin él.\n"
                               + _lista(fs) + "\nDevuelve la diapositiva completa en JSON.", json.dumps(plano, ensure_ascii=False), 1200, deep._ESQ[lay], hecho)      # noqa: SLF001
        except (Retry, GenError):
            pass
    return density_guard.fit_slide(_sin_relleno(s, fs), 44)                     # sin modelo, o si no acierta: se acorta por reglas y el detalle queda en las notas


def _sin_relleno(v, fs: list[dict]):
    """Quita la frase (o la viñeta) que lleva un texto por rellenar: mejor que falte a que se entregue «XX %»."""
    malos = [f["text"] for f in fs if f["code"] == "placeholder" and f.get("text")]
    if not malos:
        return v

    def limpia(x):
        if isinstance(x, str):
            if not any(m in x for m in malos):
                return x
            return " ".join(p for p in re.split(r"(?<=[.!?。])\s+", x) if not any(m in p for m in malos)).strip()
        if isinstance(x, list):
            ys = [limpia(y) for y in x]
            return [y for y, o in zip(ys, x, strict=True) if y not in ("", {}) or o in ("", {})] if all(isinstance(o, (str, dict)) for o in x) else ys
        if isinstance(x, dict):
            d = {k: limpia(y) for k, y in x.items()}
            return {} if any(x.get(k) and not d.get(k) for k in ("title", "value", "label") if k in x) and "layout" not in x else d
        return x
    out = limpia(copy.deepcopy(v))
    if isinstance(v, dict) and v.get("title") and not out.get("title"):
        out["title"] = re.sub(r"\s{2,}", " ", re.sub("|".join(map(re.escape, malos)), "", v["title"])).strip(" :–-") or "·"
    return out


async def _bloque(call: Call | None, b: dict, fs: list[dict]) -> list[dict]:
    if call is not None and b.get("type") in ("paragraph", "list", "table", "heading"):
        from app.artifacts.kinds import docs as K
        md = K.to_markdown({"title": "", "show_title": False, "blocks": [b]}).strip()
        try:
            bs = await _pide(call, "Corrige SOLO estos problemas del fragmento. No añadas nada nuevo; si falta un dato, escribe la frase sin él.\n" + _lista(fs) + "\nDevuelve solo el fragmento corregido, en Markdown.", md, 900, None, T._bloques)      # noqa: SLF001
            if bs and bs[0]["type"] == b["type"]:
                return [{**bs[0], **({"id": b["id"]} if b.get("id") else {})}, *bs[1:]]
        except (Retry, GenError):
            pass
    n = _sin_relleno(b, fs)
    return [n] if n.get("text") or n.get("items") or n.get("rows") or n.get("chart") else []


async def _general(call: Call, art: dict, content: dict, probs: dict, limit: int) -> dict:
    """Lienzo, pizarra, panel, página y hoja: la edición normal de su tipo, con la orden cerrada a lo que falla."""
    lineas = [("- " + (f"parte {i + 1}: " if i is not None else "") + f["message"]) for i, fs in probs.items() for f in _graves(fs)[:4]][:14]
    job = Job(art["type"], "edit", "Corrige SOLO estos defectos, sin cambiar el sentido, los datos ni lo que no se cita:\n" + "\n".join(lineas), content, art["title"], limit=limit)
    p, construye = gen.RECIPES[art["type"]]
    job.final = True
    r = await call(gen._messages(job, p(job)), p(job).tokens, p(job).schema, 0.2)                 # noqa: SLF001
    return _kinds.get(art["type"]).validate((await asyncio.to_thread(construye, job, r["text"], bool(r.get("truncated")))).content)


async def _corrige(call: Call | None, art: dict, content: dict, probs: dict, limit: int) -> dict:
    kind, malas = art["type"], {i: _graves(fs) for i, fs in probs.items() if _graves(fs)}
    if kind == "slides":
        sl = list(content["slides"])
        cambia: dict[str, str] = {}
        orden = [i for i in sorted(malas, key=lambda i: (sl[i]["layout"] == "agenda", -len(malas[i]))) if i is not None][:MAX_FIXES]
        for i in orden:
            if sl[i]["layout"] == "agenda":                                     # el índice copia títulos: primero se pone al día con los que se acaban de corregir
                sl[i] = {**sl[i], "bullets": [cambia.get(b, b) for b in sl[i].get("bullets") or []]}
                if not any(m and m in " ".join(sl[i]["bullets"]) for m in (f.get("text") for f in malas[i])):
                    continue
            n = await _slide(call, sl[i], malas[i])
            if n.get("title") and sl[i].get("title"):
                cambia[sl[i]["title"]] = n["title"]
            sl[i] = n
        sl = [{**s, "bullets": [cambia.get(b, b) for b in s.get("bullets") or []]} if s["layout"] == "agenda" else s for s in sl]
        return tidy(kind, {**content, "slides": sl}, created=False)
    if kind == "docs":
        out = []
        for i, b in enumerate(content["blocks"]):
            out += await _bloque(call, b, malas[i]) if i in malas else [b]
        return {**content, "blocks": out or content["blocks"]}
    if kind == "sheet" and any(f["code"] == "formula_error" for fs in malas.values() for f in fs) and "sheets" in content and call is None:
        return deep._sin_errores(copy.deepcopy(content))                                          # noqa: SLF001
    limpio = content
    if (clave := _LISTAS.get(kind)) and any(f["code"] == "placeholder" for fs in malas.values() for f in fs) and call is None:
        limpio = {**content, clave: [_sin_relleno(x, malas[i]) if i in malas else x for i, x in enumerate(content[clave])]}
    return await _general(call, art, limpio, malas, limit) if call is not None else limpio


# ── la mirada de un modelo de visión ──
_VER = obj({"issues": arr(obj({"n": {"type": "integer"}, "problem": T._STR, "fix": T._STR}), 0, 6)})      # noqa: SLF001


async def look(see: Call, r: dict) -> dict[int, list[dict]]:
    """Una sola pasada sobre la hoja de contactos: ritmo, repetición, vistas vacías o que chirrían. Devuelve qué vistas repasar y por qué."""
    import base64

    from app.environments.artifact_renderer import contact_sheet
    from app.vision import core
    ims = [im for v in r["views"][:20] if (im := await asyncio.to_thread(visual.image, v, 640)) is not None]
    if not ims:
        return {}
    hoja = await asyncio.to_thread(contact_sheet, ims, 4 if len(ims) > 4 else 2)
    msg = {"role": "user", "content": f"Eres director de arte. La imagen reúne las {len(ims)} páginas de un mismo trabajo, numeradas. Señala SOLO defectos que se vean: textos cortados o pisados, páginas casi vacías, letra ilegible, "
                                      "algo que desentona con el resto. `n` es el número de la página. Si está bien, `issues` vacío. Devuelve JSON {issues}.", "images": [base64.b64encode(core.png(hoja)).decode()]}
    d = parse_json((await see([msg], 700, _VER, 0.1))["text"])
    out: dict[int, list[dict]] = {}
    for x in items(d, "issues"):
        i = base.integer(x.get("n"))
        if i and 1 <= i <= len(ims) and str(x.get("problem") or "").strip():
            out.setdefault(i - 1, []).append({"code": "critique", "severity": "warn", "message": base.one_line(f"{x['problem']} → {x.get('fix') or ''}", 240)})
    return out


# ── el control ──
async def run(store, art: dict, content: dict, *, call: Call | None, see: Call | None = None, ask: str = "", created: bool = False, limit: int = 24_000,
              emit: Callable[[dict], None] = lambda _e: None, rounds: int = ROUNDS) -> tuple[dict, dict]:
    kind = art["type"]
    antes = None if created else art["content"]
    content = _kinds.get(kind).validate(tidy(kind, content, created=created))
    emit({"type": "phase", "phase": "checking", "attempt": 1})
    r = await asyncio.to_thread(inspect, store, art, content, before=antes, ask=ask)
    corregidas: set = set()
    miradas = 0
    if see is not None and created and r["image"]:
        try:
            vistas = await look(see, r)
            miradas = min(20, r["pages"])
            if kind == "slides":
                for i, fs in vistas.items():
                    r["problems"].setdefault(i, []).extend(fs)
        except Exception:                                # noqa: BLE001 — la opinión es un extra: si el modelo no sabe mirar, queda lo medido
            pass
    for n in range(1, rounds + 1):
        malas = {i: _graves(fs) for i, fs in r["problems"].items() if _graves(fs)}
        if not malas:
            break
        emit({"type": "phase", "phase": "polishing", "attempt": n, "parts": len(malas)})
        try:
            nuevo = _kinds.get(kind).validate(await _corrige(call, art, content, r["problems"], limit))
        except (Retry, GenError, ValueError):
            break
        if nuevo == content:
            if call is None:
                break
            call = None                                  # el modelo no lo ha tocado: última vuelta por reglas
            continue
        r2 = await asyncio.to_thread(inspect, store, art, nuevo, before=antes, ask=ask)
        opinion = any(f["code"] == "critique" for fs in malas.values() for f in fs)
        if _nota(r2) > _nota(r) or (opinion and _nota(r2)[:1] >= _nota(r)[:1] and (r2["score"] or 0) >= (r["score"] or 0)):
            corregidas |= set(malas)
            content, r = nuevo, r2
        elif call is not None:
            call = None                                  # la corrección no mejora: se tira y se prueba una vez por reglas
        else:
            break
    if kind == "slides" and created and any(f["code"] == "too_much_text" for fs in r["problems"].values() for f in fs):      # el modelo no lo ha acortado: por reglas
        content = _kinds.get(kind).validate({**content, "slides": density_guard.slides(content["slides"], split=False)})
        r = await asyncio.to_thread(inspect, store, art, content, before=antes, ask=ask)
    quedan = [f for fs in r["problems"].values() for f in fs]
    if any(f.get("blocking") for f in quedan):           # último recurso: un texto por rellenar no se entrega nunca
        limpio = await _corrige(None, art, content, r["problems"], limit)
        try:
            content = _kinds.get(kind).validate(limpio)
            corregidas |= {i for i, fs in r["problems"].items() if any(f.get("blocking") for f in fs)}
            r = await asyncio.to_thread(inspect, store, art, content, before=antes, ask=ask)
            quedan = [f for fs in r["problems"].values() for f in fs]
        except ValueError:
            pass
    sello = {"pages": r["pages"], "fixed": len(corregidas), "score": r["score"], "ok": not any(f["severity"] == "error" for f in quedan), "seen": miradas, "image": r["image"],
             "left": [f["message"] for f in quedan if f["severity"] == "error"][:4]}
    emit({"type": "artifact.verified", "kind": kind, **sello})
    return content, sello
