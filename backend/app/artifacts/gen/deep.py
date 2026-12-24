"""deep.py — crear a fondo: primero un plan y luego cada parte con su propia petición, en vez de pedir la pieza entera de una vez.

Un modelo local al que se le pide «un informe» en una sola respuesta entrega una página; al que se le pide «el apartado 3, unas 300 palabras,
con una tabla» le sale un apartado de verdad. Por eso:
  · presentaciones: plan de 8 a 15 vistas y después de tres en tres, cada una con el esquema JSON de SU diseño (no puede dejar huecos);
  · documentos: plan de apartados y después uno a uno en Markdown, con las tablas, notas y gráficos que pide el plan;
  · hojas: supuestos y tablas con columnas tipadas; el resumen, los totales y las fórmulas entre pestañas los escribe el código, no el modelo.
Todas las peticiones de una misma pieza empiezan igual (encargo + plan), así que el motor reutiliza lo ya leído. Cada parte terminada se
anuncia con `artifact.section_ready` para verla llegar. No se guarda nada hasta el final, en una sola revisión."""
from __future__ import annotations

import re
from collections.abc import Awaitable, Callable

from app.artifacts.gen import text as T
from app.artifacts.gen.base import S, Built, GenError, Job, Retry, arr, clip, data_block, integer, items, obj, one_line, parse_json, plain
from app.environments import density_guard
from app.environments import design_system as D

Call = Callable[..., Awaitable[dict]]
KINDS = ("slides", "docs", "sheet")
ATTEMPTS = 2
MIN_SLIDES, MAX_SLIDES = 8, 15
_STR = S()

# Piezas que son cortas por naturaleza, o porque se pide así: una sola petición, como hasta ahora.
_CORTO = re.compile(r"(?<!\w)(?:brev[eí]\w*|cort[oa]s?|curt[as]?|simple|sencill\w*|senzill\w*|rápid\w*|ràpid\w*|short|brief|quick|small|kurz\w*|einfach\w*|court\w*|rapide|petit\w*|"
                    r"una (?:sola )?(?:p[áà]gina|hoja|cara)|one[- ]page\w*|one[- ]pager|eine seite|une page|resumen de \d+ l[íi]neas|"
                    r"carta|cartas|letter|brief an|lettre|correo|e-?mail|nota|memo|acta|recibo|factura|invoice|rechnung|receta|recipe|lista|llista|checklist|list|poema|poem|cuento)(?!\w)|简短|一页|信件|邮件|清单", re.I)
_OSCURO = re.compile(r"(?<!\w)(?:oscur\w*|fosc\w*|dark|negr[oa]s?|black|dunk\w+|schwarz\w*|sombre|noir\w*)(?!\w)|深色|黑色", re.I)
_CLARO = re.compile(r"(?<!\w)(?:clar[oa]s?|light|blanc[oa]?s?|white|hell\w*|weiß\w*)(?!\w)|浅色|白色", re.I)
_COLOR = re.compile(r"(?<!\w)(?:azul\w*|verd[eo]s?|roj[oa]s?|naranja\w*|morad[oa]s?|violeta\w*|lila|rosa\w*|amarill\w*|turquesa\w*|granate|dorad[oa]|blau\w*|vermell\w*|taronja|groc\w*|"
                    r"blue|green|red|orange|purple|pink|yellow|teal|gold|grün\w*|rot\w*|gelb\w*|bleu\w*|vert\w*|rouge\w*|jaune\w*|#[0-9a-f]{6})(?!\w)|[蓝绿红橙紫粉黄]色?", re.I)
_CITA = re.compile(r"(?<!\w)(?:cita\w*|frase\w*|testimoni\w*|quote\w*|zitat\w*|citation\w*|t[ée]moignage\w*)(?!\w)|引用|名言|[«“\"][^»”\"]{12,}[»”\"]", re.I)

ORIENTATIVO = {"es": "Cifras orientativas", "ca": "Xifres orientatives", "en": "Illustrative figures", "de": "Beispielwerte", "fr": "Chiffres indicatifs", "zh": "示例数据"}
_REVISA = {"es": "Las cifras que no estaban en la petición son orientativas. Compruébalas antes de usar este documento.", "ca": "Les xifres que no eren a la petició són orientatives. Comprova-les abans de fer servir aquest document.",
           "en": "Figures that were not in the request are illustrative. Check them before using this document.", "de": "Zahlen, die nicht in der Anfrage standen, sind Beispielwerte. Prüfe sie, bevor du dieses Dokument verwendest.",
           "fr": "Les chiffres absents de la demande sont indicatifs. Vérifie-les avant d’utiliser ce document.", "zh": "请求中没有的数字仅为示例，使用本文档前请核实。"}
_DATO = re.compile(r"\d+(?:[.,]\d+)*(?=\s?(?:%|‰|€|\$|£|(?:euros?|d[óo]lar\w*|dollars?|CHF|EUR|USD|millon\w*|million\w*|Mio)\b))|(?<=[$£€])\d+(?:[.,]\d+)*", re.I)
_INDICE = {"es": "Contenido", "ca": "Contingut", "en": "Agenda", "de": "Agenda", "fr": "Sommaire", "zh": "目录"}


def applies(job: Job) -> bool:
    """¿Se crea a fondo? Solo al crear, y salvo que la pieza sea corta por naturaleza o se pida corta."""
    if job.kind not in KINDS or job.mode != "create" or job.extra.get("append"):
        return False
    if job.kind == "slides":
        n = T.requested(job)
        return n > 5 if n else not re.search(r"(?<!\w)(?:brev[eí]\w*|cort[oa]s?|short|kurz\w*|courte?s?|curta)(?!\w)|简短", job.ask, re.I)
    if job.kind == "docs" and (n := pages(job.ask)):
        return n > 1
    return not _CORTO.search(job.ask)


def pages(ask: str) -> int | None:
    m = re.search(r"(?<!\w)(\d{1,2})\s*(?:-\s*\d{1,2}\s*)?(?:p[áà]gin\w*|pages?|seiten?|页)", ask, re.I)
    return min(30, int(m.group(1))) if m else None


# ── tema ──
def _temas() -> str:
    return "\n".join(f"  {t['id']}: {t['description']}" for t in D.catalog())


def theme(job: Job, elegido, color=None) -> dict:
    """Estilo de la pieza: el que ya tenía elegido la persona; si no, el que propone el modelo entre los de la app, respetando lo que se pide a la letra."""
    actual = job.content.get("theme")
    if actual and (job.extra.get("keep_theme") or (job.kind != "slides" and actual.get("system"))):
        return actual
    if job.extra.get("guide"):                                                          # el proyecto tiene su guía de diseño: manda sobre lo que proponga el modelo
        return D.to_content(job.extra["guide"].style)
    t = elegido if elegido in D.THEME_IDS else "ocean_brief"
    oscuros = [x["id"] for x in D.catalog() if x["dark"]]
    if _OSCURO.search(job.ask) and t not in oscuros:
        t = "executive_dark"
    elif t in oscuros and _CLARO.search(job.ask):
        t = "ocean_brief"
    tokens = {}
    if color and _COLOR.search(job.ask) and D.hex6(color):
        tokens = {"primary": D.hex6(color)}
    try:
        st = D.resolve(t, tokens=tokens)
        if tokens and D.contrast_problems(st.colors):
            st = D.resolve(t)
    except ValueError:
        st = D.resolve(t)
    return D.to_content(st)


_TEMA = {"theme": S(enum=list(D.THEME_IDS)), "color": _STR, "lang": _STR}


def _tema_doc() -> str:
    return ("`theme`: el estilo que mejor le va al asunto, de esta lista:\n" + _temas() + "\n`color`: vacío, salvo que la petición nombre un color; entonces, ese color en #rrggbb. "
            "`lang`: idioma de la petición, dos letras.")


def _idioma(d: dict, job: Job) -> str:
    v = str(d.get("lang") or "")[:2].lower()
    return v if re.fullmatch(r"[a-z]{2}", v) else str(job.content.get("lang") or "es")[:2]


# ── conversación ──
class Talk:
    """Mismo principio en todas las peticiones; lo que cambia va siempre al final."""

    def __init__(self, job: Job, call: Call, que: str):
        from app.artifacts.gen import _system
        self.call = call
        partes = [que, "PETICIÓN: " + job.ask]
        if job.extra.get("rule"):
            partes.append(job.extra["rule"])
        if job.extra.get("skill"):
            partes.append(job.extra["skill"])
        if job.history:
            partes.append("Peticiones anteriores de esta persona: " + " | ".join(clip(h, 300) for h in job.history[-4:]))
        if job.context:
            partes.append("Archivos que adjunta la persona (la fuente de los datos y las cifras):\n" + data_block(clip(job.context, max(2000, job.limit - 4000))))
        self.base = [{"role": "system", "content": _system()}, {"role": "user", "content": "\n\n".join(partes)}]

    def plan(self, resumen: str) -> None:
        """Fija el plan: desde aquí forma parte del principio común."""
        self.base = [*self.base, {"role": "assistant", "content": "Plan:\n" + resumen}]

    async def ask(self, orden: str, tokens: int, schema: dict | None, build: Callable[[str, bool], object], temperature: float = 0.6):
        fallo = None
        msgs = [*self.base, {"role": "user", "content": orden}] if self.base[-1]["role"] == "assistant" else [*self.base[:-1], {"role": "user", "content": self.base[-1]["content"] + "\n\n" + orden}]
        for n in range(1, ATTEMPTS + 1):
            extra = [{"role": "assistant", "content": clip(fallo[0], 4000) or "(vacío)"}, {"role": "user", "content": fallo[1]}] if fallo else []
            r = await self.call([*msgs, *extra], tokens, schema, temperature if n == 1 else 0.3)
            try:
                return build(r["text"], bool(r.get("truncated")))
            except Retry as exc:
                fallo = (r["text"], str(exc))
        raise GenError("no_result", fallo[1] if fallo else "")


# ── presentaciones ──
_NOTAS = {"notes": _STR}
_ESQ = {
    "bullets": obj({"title": _STR, "bullets": arr(_STR, 3, 5), **_NOTAS}),
    "cards": obj({"title": _STR, "cards": arr(obj({"title": _STR, "text": _STR}), 3, 6), **_NOTAS}),
    "two_columns": obj({"title": _STR, "left_title": _STR, "left": arr(_STR, 2, 4), "right_title": _STR, "right": arr(_STR, 2, 4), **_NOTAS}),
    "kpi": obj({"title": _STR, "kpis": arr(obj({"value": _STR, "label": _STR, "delta": _STR}), 3, 3), **_NOTAS}),
    "timeline": obj({"title": _STR, "steps": arr(obj({"when": _STR, "title": _STR, "text": _STR}), 3, 5), **_NOTAS}),
    "table": obj({"title": _STR, "header": arr(_STR, 2, 5), "rows": arr(arr(_STR, 2, 5), 3, 6), **_NOTAS}),
    "chart": obj({"title": _STR, "kind": S(enum=["bar", "line", "pie", "waterfall"]), "categories": arr(_STR, 3, 8), "series": arr(obj({"name": _STR, "values": arr({"type": "number"}, 3, 8)}), 1, 3),
                  "bullets": arr(_STR, 1, 3), **_NOTAS}),
    "quote": obj({"quote": _STR, "author": _STR, **_NOTAS})}
_COMO = {
    "bullets": "de 3 a 5 `bullets` con la forma «Idea: explicación concreta»",
    "cards": "de 3 a 6 `cards` {title de 1 a 4 palabras, text de una frase de menos de 16 palabras}",
    "two_columns": "`left_title` y `right_title` (qué se compara) y de 2 a 4 frases cortas en `left` y en `right`",
    "kpi": "3 `kpis` {value: la cifra con su unidad, label: qué mide, delta: la variación o el contexto}",
    "timeline": "de 3 a 5 `steps` {when: fecha o fase, title de 1 a 4 palabras, text de una frase corta}",
    "table": "`header` y `rows`, celdas de pocas palabras, todas con un dato (nada de «N/A»): si una columna no vale para todas las filas, elige otras columnas",
    "chart": "`kind` (bar compara, line evoluciona, pie reparte, waterfall explica cómo se pasa de una cifra a otra: primero la de partida, luego las variaciones con su signo y al final el total), `categories`, `series` {name, values} con un valor por categoría y de 1 a 3 `bullets` con lo que se concluye",
    "quote": "`quote` literal de la petición o de los archivos, y su `author`"}
_ORDEN = re.compile(r"\w+(?:ar|er|ir|re)(?:los?|las?|se)?\s", re.I)                  # «Explicar por qué…»: una nota del plan, no una frase para el público
_VISTAS = {"bullets": "ideas desarrolladas", "cards": "ideas del mismo rango (pilares, ventajas, riesgos, servicios)", "two_columns": "dos opciones o dos caras", "kpi": "tres cifras clave", "timeline": "fases, pasos o historia",
           "table": "comparación con varias columnas", "chart": "evolución o reparto de cifras", "quote": "una cita literal", "section": "separador entre bloques"}


def _reparte(vistas: list[dict], libre: bool, lang: str, con_cita: bool) -> list[dict]:
    """El ritmo de la presentación, aunque el plan venga plano: portada, índice si es larga, nunca tres vistas seguidas iguales y al menos cuatro diseños."""
    v = [dict(x) for x in vistas]
    v[0]["layout"] = "title"
    cuerpo = [x for x in v[1:] if x["layout"] != "title"]
    for x in cuerpo:
        if x["layout"] == "quote" and not con_cita or x["layout"] not in (*_ESQ, "section", "agenda"):
            x["layout"] = "cards"
    seps = [i for i, x in enumerate(cuerpo) if x["layout"] == "section"]
    if len(seps) > max(1, len(cuerpo) // 4):
        for i in seps[max(1, len(cuerpo) // 4):]:
            cuerpo[i]["layout"] = "bullets"
    cambio = {"bullets": "cards", "cards": "two_columns", "two_columns": "cards", "table": "cards", "chart": "table", "kpi": "chart", "timeline": "cards", "section": "bullets"}
    for i in range(1, len(cuerpo)):
        if cuerpo[i]["layout"] == cuerpo[i - 1]["layout"] and (i > 1 and cuerpo[i - 2]["layout"] == cuerpo[i]["layout"] or cuerpo[i]["layout"] == "section"):
            cuerpo[i]["layout"] = cambio.get(cuerpo[i]["layout"], "cards")
    faltan = [d for d in ("cards", "timeline", "two_columns", "table") if d not in {x["layout"] for x in cuerpo}]
    while len(cuerpo) >= 6 and len({x["layout"] for x in cuerpo} - {"section", "agenda"}) < 4 and faltan:
        veces: dict[str, list[int]] = {}
        for i, x in enumerate(cuerpo):
            if x["layout"] not in ("section", "agenda"):
                veces.setdefault(x["layout"], []).append(i)
        repetido = max(veces.values(), key=len)
        if len(repetido) < 2:
            break
        cuerpo[repetido[len(repetido) // 2]]["layout"] = faltan.pop(0)
    agenda = [x for x in cuerpo if x["layout"] == "agenda"]
    cuerpo = [x for x in cuerpo if x["layout"] != "agenda"]
    if agenda or (libre and len(cuerpo) >= 7):
        cuerpo.insert(0, {"layout": "agenda", "title": (agenda[0]["title"] if agenda else "") or _INDICE.get(lang, _INDICE["en"]), "idea": ""})
    return [v[0], *cuerpo]


def agenda_points(slides: list[dict]) -> list[str]:
    """Lo que dice el índice sale de los títulos que hay de verdad: los separadores si los hay; si no, las vistas repartidas."""
    seps = [s["title"] for s in slides if s["layout"] == "section" and s.get("title")]
    if len(seps) >= 3:
        return [plain(x, 90) for x in seps[:7]]
    tit = [re.sub(r"\s\(\d/\d\)$", "", s["title"]) for s in slides if s["layout"] not in ("title", "agenda", "quote", "section") and s.get("title")]
    tit = list(dict.fromkeys(tit))
    paso = max(1, -(-len(tit) // 6))
    return [plain(x, 90) for x in tit[::paso][:7]]


def _vacia(c) -> bool:
    return str(c or "").strip().casefold() in ("", "-", "–", "—", "n/a", "na", "n.a.", "n/d", "nd")


def _con_cifras(s: dict) -> bool:
    return s["layout"] in ("kpi", "chart") or (s["layout"] == "table" and any(re.search(r"\d", c) for r in s["table"]["rows"] for c in r[1:]))


def _numeros(t: str) -> set[str]:
    return {re.sub(r"[.,](?=\d{3}\b)", "", x) for x in re.findall(r"\d+(?:[.,]\d+)*", t)}


def orientativo(job: Job, s: dict, lang: str) -> None:
    """Una cifra que no está en la petición ni en los archivos se dice que es orientativa. Lo decide el código: el modelo no siempre lo avisa."""
    if s.get("source") or not _con_cifras(s):
        return
    import json
    suyas = _numeros(json.dumps({k: s[k] for k in ("kpis", "table", "chart") if k in s}, ensure_ascii=False)) - {"0", "1"}
    if suyas - _numeros(job.ask + " " + job.context):
        s["source"] = ORIENTATIVO.get(lang, ORIENTATIVO["en"])


def _ideas_sueltas(t: str) -> str:
    """Varias líneas seguidas que empiezan por una idea en negrita son una lista: en Markdown se fundirían en un solo párrafo."""
    ls = t.split("\n")
    es = [bool(re.match(r"\s{0,3}\*\*[^*\n]{2,80}\*\*\s*\S", x)) for x in ls]
    return "\n".join("- " + x.strip() if es[i] and ((i and es[i - 1]) or (i + 1 < len(ls) and es[i + 1])) else x for i, x in enumerate(ls))


async def slides(job: Job, call: Call, phase, emit) -> Built:
    n = T.requested(job)
    lo, hi = (n, n) if n else (MIN_SLIDES + 1, 12)
    previas = [s.get("title", "") for s in job.content.get("slides") or [] if s.get("title")]
    charla = Talk(job, call, "Vas a preparar una presentación completa y profesional, por partes: primero el plan y después cada diapositiva.")
    con_cita = bool(_CITA.search(job.ask + " " + job.context[:20_000]))
    dis = [d for d in _VISTAS if d != "quote" or con_cita]
    phase("planning", 1)

    def plan(t: str, _c: bool) -> dict:
        d = parse_json(t)
        vs = [{"layout": str(x.get("layout")), "title": plain(x.get("title"), 90), "idea": one_line(x.get("idea"), 260)} for x in items(d, "slides")]
        vs = [x for x in vs if x["title"]]
        if len(vs) < lo:
            raise Retry(f"El plan trae {len(vs)} diapositivas y hacen falta {lo if n else f'entre {lo} y {hi}'}. Devuelve el plan completo.")
        return {**d, "slides": vs[:hi]}
    d = await charla.ask(
        f"Escribe el PLAN de la presentación: {f'EXACTAMENTE {n} diapositivas contando la portada' if n else f'entre {lo} y {hi} diapositivas'}. Cuenta una historia: situación, qué pasa y por qué importa, propuesta o contenido desarrollado, prueba, y cierre con lo que hay que hacer.\n"
        "Cada diapositiva: `layout`, `title` (la idea principal dicha en una frase de menos de 60 caracteres, no un tema suelto) e `idea` (lo que afirma, con los datos concretos que usará; una frase para el público, no una instrucción).\n"
        "Diseños (`layout`): title (solo la primera), " + ", ".join(f"{k} ({v})" for k, v in _VISTAS.items() if k in dis) + ". Usa al menos cuatro distintos y no repitas el mismo dos veces seguidas.\n"
        + _tema_doc() + (f"\nSigue esta estructura si encaja: {' · '.join(previas)}." if len(previas) > 2 else "") + "\nDevuelve JSON: {title, subtitle, theme, color, lang, slides}.",
        2600, obj({"title": _STR, "subtitle": _STR, **_TEMA, "slides": arr(obj({"layout": S(enum=["title", *dis]), "title": _STR, "idea": _STR}), lo, hi)}), plan, 0.7)
    lang = _idioma(d, job)
    vistas = _reparte(d["slides"], not n, lang, con_cita)
    titulo = plain(d.get("title"), 120) or vistas[0]["title"]
    nuevo = {**job.content, "title": titulo, "lang": lang, "theme": {**theme(job, d.get("theme"), d.get("color")), "master": "plain"}}
    charla.plan("\n".join(f"{i}. [{v['layout']}] {v['title']}" + (f": {v['idea']}" if v["idea"] else "") for i, v in enumerate(vistas, 1)))
    hechas: dict[int, dict] = {0: {"layout": "title", "title": titulo, **({"subtitle": sub} if (sub := plain(d.get("subtitle") or vistas[0]["idea"], 160)) else {})}}
    for i, v in enumerate(vistas):
        if v["layout"] == "section":
            hechas[i] = {"layout": "section", "title": v["title"], **({"subtitle": plain(v["idea"], 140)} if v["idea"] and not _ORDEN.match(v["idea"]) else {})}
    pide = [i for i, v in enumerate(vistas) if v["layout"] in _ESQ]
    total = sum(v["layout"] != "agenda" for v in vistas)                          # el índice se rellena solo, al final

    def lista(i: int) -> None:
        from app.artifacts import slide_view
        from app.environments.layers import svg_from_board
        try:
            e = slide_view.one({**nuevo, "slides": [hechas[i]]}, None, i, sum(vistas[k]["layout"] == "section" for k in range(i + 1)))
            svg = svg_from_board(e.board)
        except (ValueError, KeyError):
            svg = ""
        emit({"type": "artifact.section_ready", "kind": "slides", "n": i + 1, "done": len(hechas), "total": total, "title": hechas[i].get("title", ""), "svg": svg})
    for i in sorted(hechas):
        lista(i)

    def una(i: int, r: dict) -> dict:
        x, lay = r.get(f"d{i + 1}"), vistas[i]["layout"]
        if not isinstance(x, dict):
            raise Retry(f"Falta `d{i + 1}`. Devuelve todas las diapositivas pedidas.")
        if lay == "table":
            x = {**x, "table": {"header": x.get("header"), "rows": x.get("rows")}}
            cs = [c for f in x["table"]["rows"] or [] if isinstance(f, list) for c in f[1:]]
            if cs and sum(_vacia(c) for c in cs) * 3 > len(cs):
                raise Retry(f"La tabla de `d{i + 1}` está casi vacía. Ponla del revés o cambia las columnas para que cada celda lleve su dato.")
        elif lay == "chart":
            x = {**x, "chart": {q: x.get(q) for q in ("kind", "categories", "series")}}
        s = T.slide({**x, "layout": lay, "title": x.get("title") or vistas[i]["title"]})
        if s["layout"] == "section":
            raise Retry(f"`d{i + 1}` ha llegado vacía. Rellena todos sus campos con contenido concreto.")
        return s

    def pide_vistas(tanda: list[int]) -> str:
        return ("Escribe " + ("ahora la diapositiva " if len(tanda) == 1 else "ahora las diapositivas ") + ", ".join(str(i + 1) for i in tanda) + " del plan, con contenido real y concreto (nombres, cifras, ejemplos), sin repetir lo de las demás.\n"
                + "\n".join(f"- `d{i + 1}` («{vistas[i]['title']}»): title (menos de 60 caracteres), {_COMO[vistas[i]['layout']]}" for i in tanda)
                + "\nComo mucho 50 palabras a la vista en cada una; el desarrollo va en `notes`: de 2 a 4 frases con lo que diría quien presenta. Texto sin Markdown. Devuelve JSON.")
    for k in range(0, len(pide), 3):
        tanda = pide[k:k + 3]
        phase("writing", 1)

        buenas: dict[int, dict] = {}

        def vista(t: str, _c: bool, tanda=tanda, buenas=buenas) -> dict[int, dict]:
            r, mal = parse_json(t), ""
            for i in tanda:
                try:
                    buenas[i] = una(i, r)
                except Retry as exc:
                    mal = mal or str(exc)
            if mal and len(buenas) < len(tanda):
                raise Retry(mal)
            return buenas
        orden = pide_vistas(tanda)
        try:
            await charla.ask(orden, 700 + 650 * len(tanda), obj({f"d{i + 1}": _ESQ[vistas[i]["layout"]] for i in tanda}), vista)
        except GenError as exc:
            if exc.code != "no_result":
                raise
            for i in [i for i in tanda if i not in buenas]:                      # la que no sale se pide sola y como lista, el diseño que cualquier modelo sabe rellenar
                vistas[i]["layout"] = "bullets"
                try:
                    buenas |= await charla.ask(pide_vistas([i]), 1300, obj({f"d{i + 1}": _ESQ["bullets"]}), lambda t, _c, i=i: {i: una(i, parse_json(t))})
                except GenError as otra:
                    if otra.code != "no_result":
                        raise
        nuevas = buenas
        for i, s in sorted(nuevas.items()):
            orientativo(job, s, lang)
            hechas[i] = s
            lista(i)
    if n:                                                                        # con número pedido no puede faltar ninguna: la que no ha salido lleva lo que decía el plan
        for i in pide:
            hechas.setdefault(i, T.slide({"layout": "bullets", "title": vistas[i]["title"], "bullets": [vistas[i]["idea"] or vistas[i]["title"]]}))
    sl = [hechas[i] if i in hechas else {"layout": "agenda", "title": v["title"], "bullets": []} for i, v in enumerate(vistas) if i in hechas or v["layout"] == "agenda"]
    if len(sl) < 5:
        raise GenError("no_result", "")
    for s in sl:
        if s["layout"] == "agenda":
            s["bullets"] = agenda_points(sl)
    sl = density_guard.slides(sl, split=not n, fit=False)                       # acortar es cosa del control, que primero se lo pide al modelo
    if n:
        sl = sl[:n]
    return Built({**nuevo, "slides": sl}, title=titulo, counts={"slides": len(sl)})


# ── documentos ──
_PARTES = {"tabla": "una tabla en Markdown con cabecera y al menos 3 filas de datos concretos", "lista": "una lista de 3 a 6 puntos, cada uno «**Idea.** explicación»", "aviso": "una nota destacada: una línea que empieza por «> » con el dato o la advertencia que no se puede pasar por alto",
           "pasos": "una lista numerada con los pasos, en orden", "apartados": "2 o 3 subapartados con «### Título»", "grafico": ""}
_RESUMEN = re.compile(r"(?<!\w)(?:resum\w*|summary|überblick|zusammenfassung|synth[èe]se|résumé)(?!\w)|摘要", re.I)
_AVISO = re.compile(r"(?<!\w)(?:riesgo\w*|cuidado|atenci[óo]n?|advertencia|risc\w*|risk\w*|warning|caution|achtung|risik\w*|attention|risque\w*)(?!\w)|注意|风险", re.I)
_GRAF = obj({"title": _STR, "kind": S(enum=["bar", "line", "pie", "waterfall"]), "categories": arr(_STR, 3, 10), "series": arr(obj({"name": _STR, "values": arr({"type": "number"}, 3, 10)}), 1, 3)})


def blocks_from(md: str, titulo: str = "") -> list[dict]:
    """Markdown de un apartado → bloques: las citas «> …» son notas destacadas, los subtítulos cuelgan del apartado y no se repite su título."""
    m = T._ENVOLTORIO.match(md or "")                                             # noqa: SLF001
    lineas, out, trozo, cita, codigo = (m.group(1) if m else md or "").split("\n"), [], [], [], False

    def vuelca() -> None:
        if any(x.strip() for x in trozo):
            out.extend(T._bloques("\n".join(trozo)))                              # noqa: SLF001
        trozo.clear()

    def cierra() -> None:
        txt = one_line(re.sub(r"^\s*\[!\w+\]\s*", "", " ".join(x for x in cita if x)), 700)
        if txt:
            out.append({"type": "callout", "tone": "warning" if _AVISO.search(txt) else "info", "text": txt})
        cita.clear()
    for ln in lineas:
        if ln.lstrip().startswith("```"):
            codigo = not codigo
        if not codigo and (q := re.match(r"\s{0,3}>\s?(.*)", ln)):
            vuelca()
            cita.append(q.group(1).lstrip("> ").strip())
            continue
        cierra() if cita else None
        trozo.append(ln)
    cierra() if cita else None
    vuelca()
    igual = lambda a, b: re.sub(r"[\W\d_]+", "", a).casefold() == re.sub(r"[\W\d_]+", "", b).casefold()       # noqa: E731
    out = [b for b in out if b["type"] not in ("image", "page_break", "toc") and not (b["type"] == "heading" and igual(b.get("text", ""), titulo))]
    base = min((b["level"] for b in out if b["type"] == "heading"), default=2)
    for b in out:
        if b["type"] == "heading":
            b["level"] = min(3, 2 + b["level"] - base)
            b["text"] = re.sub(r"^\s*\d+(?:\.\d+)*\.?\s+", "", b["text"].replace("**", "")).rstrip(":") or b["text"]
    while out and out[-1]["type"] == "heading":
        out.pop()
    return density_guard.blocks(out)


async def docs(job: Job, call: Call, phase, emit) -> Built:
    n = pages(job.ask)
    lo, hi = (max(3, min(14, round(n * 1.2))), max(4, min(16, round(n * 1.6)))) if n else (5, 8)
    previos = [b["text"] for b in job.content.get("blocks") or [] if b.get("type") == "heading" and b.get("text")]
    charla = Talk(job, call, "Vas a escribir un documento completo y profesional, por partes: primero el plan y después cada apartado.")
    phase("planning", 1)

    def plan(t: str, _c: bool) -> dict:
        d = parse_json(t)
        aps = [{"title": one_line(re.sub(r"^\s*(?:#+\s*)?\d+(?:\.\d+)*[.)]?\s+", "", str(x.get("title") or "")).replace("**", ""), 110), "brief": one_line(x.get("brief"), 400), "parts": [p for p in x.get("parts") or [] if p in _PARTES]} for x in items(d, "sections")]
        aps = [x for x in aps if x["title"]]
        if len(aps) < min(lo, 4):
            raise Retry(f"El plan trae {len(aps)} apartados y hacen falta entre {lo} y {hi}. Devuelve el plan completo.")
        return {**d, "sections": aps[:hi]}
    d = await charla.ask(
        f"Escribe el PLAN del documento: entre {lo} y {hi} apartados que se lean seguidos, del planteamiento a las conclusiones, sin solaparse.\n"
        "Cada apartado: `title` (sin número), `brief` (qué dirá, con los datos y argumentos concretos) y `parts`: qué lleva además del texto, entre: "
        "tabla, lista, aviso (nota destacada), pasos, apartados (subtítulos), grafico (solo si hay cifras que comparar). Reparte las piezas: que haya tablas, avisos y listas, y ningún apartado con más de dos.\n"
        "`subtitle`: una frase que resuma para qué sirve el documento.\n" + _tema_doc()
        + (f"\nSigue esta estructura si encaja: {' · '.join(previos[:12])}." if len(previos) > 2 else "") + "\nDevuelve JSON: {title, subtitle, theme, color, lang, sections}.",
        2400, obj({"title": _STR, "subtitle": _STR, **_TEMA, "sections": arr(obj({"title": _STR, "brief": _STR, "parts": arr(S(enum=list(_PARTES)), 0, 3)}), lo, hi)}), plan, 0.7)
    aps, lang = d["sections"], _idioma(d, job)
    todas = {p for a in aps for p in a["parts"]}
    for k, p in ((0, "aviso"), (len(aps) // 2, "tabla"), (min(1, len(aps) - 1), "lista")):        # un plan plano también acaba con tablas, notas y listas
        if p not in todas:
            aps[k]["parts"] = [*aps[k]["parts"], p][:3]
    titulo = one_line(d.get("title"), 160) or aps[0]["title"]
    sub = one_line(str(d.get("subtitle") or "").replace("**", ""), 240)
    charla.plan(f"«{titulo}»\n" + "\n".join(f"{i}. {a['title']}: {a['brief']}" for i, a in enumerate(aps, 1)))
    palabras = "de 220 a 340" if not n else "de 280 a 420"
    orden = list(range(len(aps)))
    if len(aps) > 3 and _RESUMEN.search(aps[0]["title"]):                          # el resumen se escribe el último, cuando ya se sabe qué resume
        orden = [*orden[1:], 0]
    listos: dict[int, list[dict]] = {}
    cortado = False
    emit({"type": "artifact.section_ready", "kind": "docs", "n": 0, "done": 0, "total": len(aps), "title": titulo, "blocks": [{"type": "paragraph", "text": sub}] if sub else []})
    for i in orden:
        a = aps[i]
        phase("writing", 1)

        def seccion(t: str, corto: bool, a=a) -> tuple[list[dict], bool]:
            bs = blocks_from(_ideas_sueltas(t), a["title"])
            letras = sum(len(str(b.get("text") or b.get("items") or b.get("rows") or "")) for b in bs)
            if letras < 260:
                raise Retry("El apartado se ha quedado en casi nada. Escríbelo entero, con párrafos desarrollados y datos concretos.")
            return bs, corto
        piezas = [f"- {_PARTES[p]}" for p in a["parts"] if _PARTES[p]]
        dicho = ""
        if i == 0 and orden[-1] == 0:
            dicho = "\nLo que dicen los demás apartados:\n" + "\n".join(f"- {aps[k]['title']}: " + clip(next((b["text"] for b in listos[k] if b["type"] == "paragraph"), ""), 280) for k in sorted(listos))
        try:
            bs, corto = await charla.ask(
                f"Escribe ahora SOLO el apartado {i + 1}, «{a['title']}», completo y listo para publicar: {palabras} palabras en párrafos de 2 a 4 frases, con datos, ejemplos y razones concretas. No anuncies lo que vas a contar ni repitas lo de otros apartados."
                + ("\nIncluye además:\n" + "\n".join(piezas) if piezas else "") + dicho
                + "\nFormato: Markdown, sin escribir el título del apartado, sin imágenes ni frases de relleno. Si das cifras que no estén en la petición o en los archivos, di que son orientativas.", 1500, None, seccion)
        except GenError:
            bs, corto = [{"type": "paragraph", "text": a["brief"]}] if a["brief"] else [], False
        cortado |= corto
        if "grafico" in a["parts"]:
            try:
                g = await charla.ask(f"Para el apartado {i + 1}, «{a['title']}», devuelve en JSON UN gráfico que ayude a entenderlo: `title`, `kind`, `categories` y `series` {{name, values}}, un valor por categoría.", 500, _GRAF,
                                     lambda t, _c: _grafico(parse_json(t)), 0.3)
                falso = {"layout": "chart", "chart": g["chart"]}
                orientativo(job, falso, lang)
                bs = [*bs, {"type": "chart", "text": g["title"] + (f" ({falso['source'].lower()})" if falso.get("source") else ""), "chart": g["chart"]}]
            except GenError:
                pass
        listos[i] = bs
        emit({"type": "artifact.section_ready", "kind": "docs", "n": i + 1, "done": len(listos), "total": len(aps), "title": a["title"], "blocks": bs})
    bloques = [{"type": "paragraph", "text": sub}] if sub else []
    for i, a in enumerate(aps):
        if listos[i]:
            bloques += [{"type": "heading", "level": 1, "text": a["title"]}, *listos[i]]
    import json
    if {re.sub(r"[.,](?=\d{3}\b)", "", x) for x in _DATO.findall(json.dumps(listos, ensure_ascii=False))} - _numeros(job.ask + " " + job.context):
        bloques.insert(next((k for k, b in enumerate(bloques) if b["type"] == "heading"), 0) + 1, {"type": "callout", "tone": "info", "text": _REVISA.get(lang, _REVISA["en"])})
    nuevo = {**{k: v for k, v in job.content.items() if k not in ("font_body", "font_headings")}, "title": titulo, "lang": lang, "cover": True, "show_title": True, "page_numbers": True,
             "theme": theme(job, d.get("theme"), d.get("color")), "blocks": bloques}
    return Built(nuevo, title=titulo, counts={"blocks": len(bloques)}, notes=[{"code": "truncated"}] if cortado else [])


def _grafico(d: dict) -> dict:
    s = T.slide({"layout": "chart", "title": d.get("title") or "·", "chart": {k: d.get(k) for k in ("kind", "categories", "series")}})
    if s["layout"] != "chart":
        raise Retry("Faltan `categories` o `series` con sus valores.")
    return {"title": s["title"], "chart": s["chart"]}


# ── hojas de cálculo ──
_TIPO = {"text": "auto", "number": "auto", "currency": "auto", "percent": "auto", "date": "auto"}
_REF = re.compile(r"\{([^{}]{1,60})\}|\[([^\[\]]{1,60})\]")
_R = {"es": ("Resumen", "Supuestos", "Indicador", "Valor", "Supuesto", "Nota", "Total", "Media de", "Cifras calculadas a partir de las demás pestañas"),
      "ca": ("Resum", "Supòsits", "Indicador", "Valor", "Supòsit", "Nota", "Total", "Mitjana de", "Xifres calculades a partir de les altres pestanyes"),
      "en": ("Summary", "Assumptions", "Metric", "Value", "Assumption", "Note", "Total", "Average", "Figures computed from the other tabs"),
      "de": ("Überblick", "Annahmen", "Kennzahl", "Wert", "Annahme", "Hinweis", "Summe", "Mittelwert", "Aus den anderen Blättern berechnet"),
      "fr": ("Résumé", "Hypothèses", "Indicateur", "Valeur", "Hypothèse", "Note", "Total", "Moyenne", "Chiffres calculés à partir des autres onglets"),
      "zh": ("摘要", "假设", "指标", "数值", "假设项", "说明", "合计", "平均", "根据其他工作表计算")}


def _clave(t) -> str:
    return re.sub(r"[\W_]+", "", str(t or "")).casefold()


def _col(i: int) -> str:
    return chr(65 + i)


def _cita(nombre: str) -> str:
    return "'" + nombre.replace("'", "''") + "'"


def _moneda(ask: str) -> str:
    return next((k for k, r in (("usd", r"\$|\busd\b|d[óo]lar"), ("gbp", r"£|\bgbp\b|libras"), ("chf", r"\bchf\b|franco")) if re.search(r, ask, re.I)), "eur")


def _formato(tipo: str, vals: list, moneda: str = "eur") -> str:
    if tipo == "percent":
        return "pct"
    if tipo == "currency":
        return moneda
    return "int" if all(isinstance(v, int) or (isinstance(v, float) and v.is_integer()) for v in vals if isinstance(v, (int, float))) else "dec"


_UNIDAD = {"pct": "%", "eur": "€", "usd": "$", "gbp": "£", "chf": "CHF"}


async def sheet(job: Job, call: Call, phase, emit) -> Built:
    from app.artifacts.assemble import sheet_name
    from app.artifacts.gen import grid
    charla = Talk(job, call, "Vas a preparar un libro de cálculo profesional, por partes: primero la estructura y después los datos de cada tabla.")
    phase("planning", 1)
    col = obj({"name": _STR, "type": S(enum=list(_TIPO)), "formula": _STR})

    def plan(t: str, _c: bool) -> dict:
        d = parse_json(t)
        sup = []
        for x in items(d, "assumptions")[:12]:
            v = grid.cell(x.get("value"))
            if one_line(x.get("name"), 50) and isinstance(v, (int, float)):
                pct = "%" in str(x.get("unit") or "") or "%" in str(x.get("value") or "")
                sup.append({"name": one_line(x["name"], 50), "value": v / 100 if pct and abs(v) > 1 else v, "pct": pct, "unit": one_line(x.get("unit"), 20), "note": one_line(x.get("note"), 160)})
        tablas = []
        for x in items(d, "tables")[:4]:
            cols, vistos = [], set()
            for c in items(x, "columns")[:10]:
                nombre = one_line(c.get("name"), 40)
                if nombre and _clave(nombre) not in vistos:
                    vistos.add(_clave(nombre))
                    cols.append({"name": nombre, "type": c.get("type") if c.get("type") in _TIPO else "text", "formula": str(c.get("formula") or "").strip()})
            if len(cols) >= 2 and any(not c["formula"] for c in cols):
                tablas.append({"name": one_line(x.get("name"), 40) or "Datos", "purpose": one_line(x.get("purpose"), 160), "columns": cols})
        if not tablas:
            raise Retry("Falta al menos una tabla con sus columnas.")
        for tb in tablas:
            nombres = {_clave(c["name"]) for c in tb["columns"]}
            for c in tb["columns"]:
                for a, b in _REF.findall(c["formula"]):
                    if (a and _clave(a) not in nombres) or (b and _clave(b) not in {_clave(s["name"]) for s in sup}):
                        raise Retry(f"La fórmula de «{c['name']}» usa «{a or b}», que no existe. Las columnas van entre llaves y los supuestos entre corchetes, con su nombre exacto.")
        return {**d, "assumptions": sup, "tables": tablas}
    d = await charla.ask(
        "Diseña la ESTRUCTURA del libro.\n- `tables`: de 1 a 3 tablas, cada una en su pestaña: `name` (corto), `purpose` (una frase) y `columns` {name, type, formula}. La primera columna identifica la fila.\n"
        "- `formula`: vacía en las columnas de datos; en las que se pueden calcular, la fórmula de la fila con las columnas entre llaves y los supuestos entre corchetes: ={Unidades}*{Precio}*(1+[IVA]). Funciones en inglés.\n"
        "- `assumptions`: los valores que la persona querrá cambiar (impuestos, márgenes, objetivos, precios comunes): {name, value, unit, note}. Lista vacía si no hay ninguno.\n" + _tema_doc()
        + "\nDevuelve JSON: {title, theme, color, lang, assumptions, tables}.", 2000,
        obj({"title": _STR, **_TEMA, "assumptions": arr(obj({"name": _STR, "value": {"type": "number"}, "unit": _STR, "note": _STR}), 0, 8), "tables": arr(obj({"name": _STR, "purpose": _STR, "columns": arr(col, 2, 9)}), 1, 3)}), plan, 0.4)
    lang = _idioma(d, job)
    w, titulo = _R.get(lang, _R["en"]), one_line(d.get("title"), 80) or "Libro"
    sup, tablas = d["assumptions"], d["tables"]
    charla.plan("\n".join(f"- {t['name']}: " + ", ".join(c["name"] + (f" ({c['formula']})" if c["formula"] else f" [{c['type']}]") for c in t["columns"]) for t in tablas))
    usados = {w[0].casefold(), w[1].casefold()}
    donde = {_clave(s["name"]): f"{_cita(w[1])}!$B${i + 4}" for i, s in enumerate(sup)}
    hojas, fichas, total = [], [], len(tablas) + 1 + bool(sup)
    for t in tablas:
        datos = [c for c in t["columns"] if not c["formula"]]
        phase("writing", 1)

        def filas(txt: str, _c: bool, datos=datos) -> list[list]:
            fs = [[grid.cell(v) for v in r][:len(datos)] for r in parse_json(txt).get("rows") or [] if isinstance(r, list)]
            fs = [r + [""] * (len(datos) - len(r)) for r in fs if any(v not in ("", None) for v in r)]
            if fs and [_clave(v) for v in fs[0]] == [_clave(c["name"]) for c in datos]:
                fs = fs[1:]
            if fs and _clave(fs[-1][0]) in ("total", "totales", "totals", "summe", "sum"):
                fs = fs[:-1]                                                       # el total lo pone el código, con fórmula
            if len(fs) < 3:
                raise Retry("Faltan filas. Devuelve la tabla completa en `rows`.")
            for j, c in enumerate(datos):
                if c["type"] in ("number", "currency", "percent") and j:
                    malos = [r[j] for r in fs if isinstance(r[j], str) and r[j]]
                    if len(malos) > len(fs) // 2:
                        raise Retry(f"La columna «{c['name']}» lleva números, no texto como «{malos[0]}».")
                    if c["type"] == "percent" and sum(isinstance(r[j], (int, float)) and abs(r[j]) > 1 for r in fs) > len(fs) // 2:
                        for r in fs:
                            r[j] = r[j] / 100 if isinstance(r[j], (int, float)) else r[j]
            return fs[:60]
        fs = await charla.ask(f"Escribe ahora las filas de «{t['name']}»: entre 8 y 16, salvo que la petición diga cuántas, con datos completos y verosímiles. Cada fila lleva SOLO estos {len(datos)} valores, en este orden: "
                              + ", ".join(f"{c['name']} ({c['type']})" for c in datos) + ". Números sin símbolo ni separador de miles; porcentajes en tanto por uno; fechas AAAA-MM-DD. Sin fila de total.\nDevuelve JSON: {rows}.", 2600,
                              obj({"rows": arr(arr(grid._CELDA, len(datos), len(datos)), 4, 40)}), filas, 0.5)       # noqa: SLF001
        nombre = sheet_name(t["name"], usados, "Datos")
        letra = {_clave(c["name"]): _col(j) for j, c in enumerate(t["columns"])}
        cuerpo = []
        for i, r in enumerate(fs):
            it = iter(r)
            fila = []
            for c in t["columns"]:
                if c["formula"]:
                    f = _REF.sub(lambda m, i=i: f"{letra[_clave(m.group(1))]}{i + 4}" if m.group(1) else donde[_clave(m.group(2))], c["formula"].lstrip("=")).replace(";", ",")
                    fila.append("=" + f)
                else:
                    fila.append(next(it))
            cuerpo.append(fila)
        h, ficha = _hoja_datos(nombre, t, cuerpo, w, _moneda(job.ask))
        hojas.append(h)
        fichas.append(ficha)
        emit({"type": "artifact.section_ready", "kind": "sheet", "n": len(hojas) + 1, "done": len(hojas), "total": total, "title": nombre, "header": [c["name"] for c in t["columns"]],
              "rows": [["" if isinstance(v, str) and v.startswith("=") else v for v in r] for r in cuerpo[:8]]})
    libro = [*([_resumen(w, titulo, fichas)] if any(f["nums"] for f in fichas) else []), *hojas]
    if sup:
        libro.append(_supuestos(w, sup))
    nuevo = {**({"theme": theme(job, d.get("theme"), d.get("color"))}), "version": 2, "active": 0, "sheets": libro}
    malas = grid._errores(nuevo)                                                   # noqa: SLF001
    if malas:                                                                      # la fórmula que falla se queda en blanco, nunca un #REF! en la entrega
        nuevo = _sin_errores(nuevo)
    notas = [{"code": "formulas_removed", "n": len(malas)}] if malas else []
    if not job.context:
        notas.append({"code": "sample_values"})
    return Built(nuevo, title=titulo, counts={"rows": sum(len(f["filas"]) for f in fichas)}, notes=notas)


def _hoja_datos(nombre: str, t: dict, cuerpo: list[list], w: tuple, moneda: str) -> tuple[dict, dict]:
    cols, n = t["columns"], len(cuerpo)
    fin = 3 + n
    nums = [j for j, c in enumerate(cols) if j and c["type"] in ("number", "currency", "percent")]
    suma = [j for j in nums if cols[j]["type"] != "percent" and not re.search(r"(?<!\w)(?:precio|preu|price|preis|prix|unitari\w*|unit|tarifa|rate|media|promedio|average|edad|age|año|any|year|n[ºo]|id)(?!\w)", cols[j]["name"], re.I)]
    filas = [[t["name"]], [t["purpose"]], [c["name"] for c in cols], *cuerpo]
    if suma and n > 1:
        filas.append([w[6], *[f"=SUM({_col(j)}4:{_col(j)}{fin})" if j in suma else "" for j in range(1, len(cols))]])
    ancho = max(6, len(cols))
    ult = _col(len(cols) - 1)
    h = {"name": nombre, "columns": ancho, "header_rows": 3, "freeze": {"rows": 3, "cols": 1}, "filter": f"A3:{ult}{fin}",
         "cols": [{"type": "auto", **({"format": _formato(c["type"], [r[j] for r in cuerpo], moneda)} if j in nums else {})} for j, c in enumerate(cols)],
         "rows": [[*r, *[""] * (ancho - len(r))] for r in filas],
         "cf": [{"range": f"A3:{ult}3", "op": "not_empty", "style": {"bold": True}}]}
    if suma and n > 1:
        h["cf"].append({"range": f"A{fin + 1}:{ult}{fin + 1}", "op": "not_empty", "style": {"bold": True}})
    destaca = next((j for j in reversed(nums) if cols[j]["formula"]), nums[-1] if nums else None)
    if destaca is not None and n > 2:
        h["cf"].append({"range": f"{_col(destaca)}4:{_col(destaca)}{fin}", "op": "bar"})
        h["cf"].append({"range": f"{_col(destaca)}4:{_col(destaca)}{fin}", "op": "lt", "value": 0, "style": {"color": "#B42318", "bold": True}})
    return h, {"hoja": nombre, "titulo": t["name"], "cols": cols, "nums": nums, "suma": suma, "destaca": destaca, "fin": fin, "filas": cuerpo, "moneda": moneda}


def _resumen(w: tuple, titulo: str, fichas: list[dict]) -> dict:
    """Pestaña de resumen: indicadores y un reparto, todo con fórmulas vivas sobre las otras pestañas."""
    filas: list[list] = [[titulo], [w[8]], [w[2], w[3]]]
    elegido: list[tuple[str, str, str]] = []                                       # (rótulo, fórmula, formato)
    for f in fichas:
        elegidas = sorted(f["nums"], key=lambda j: (not f["cols"][j]["formula"], j not in f["suma"]))[:4 if len(fichas) == 1 else 3]
        for j in sorted(elegidas):
            c, rango = f["cols"][j], f"{_cita(f['hoja'])}!{_col(j)}4:{_col(j)}{f['fin']}"
            sumar = j in f["suma"]
            rotulo = (f"{w[6]} {c['name']}" if sumar and not _clave(c["name"]).startswith("total") else c["name"] if sumar else f"{w[7]} {c['name']}") + (f" ({f['titulo']})" if len(fichas) > 1 else "")
            elegido.append((rotulo, f"{'SUM' if sumar else 'AVERAGE'}({rango})", "pct" if c["type"] == "percent" else f["moneda"] if c["type"] == "currency" else "int" if sumar else "dec"))
    iguales = len({x for *_, x in elegido}) == 1
    for rotulo, formula, fmt in elegido:                                           # una columna lleva un solo formato: si se mezclan unidades, la unidad va en el rótulo
        uni = "" if iguales else _UNIDAD.get(fmt, "")
        filas.append([rotulo + (f" ({uni})" if uni else ""), f"=ROUND({formula}*100,1)" if uni == "%" else "=" + formula])
    fin_ind = len(filas)
    h: dict = {"name": w[0], "columns": 8, "header_rows": 3, "freeze": {"rows": 3, "cols": 0}, "cf": [{"range": "A3:B3", "op": "not_empty", "style": {"bold": True}}, {"range": f"B4:B{fin_ind}", "op": "not_empty", "style": {"bold": True}}]}
    f = next((f for f in fichas if f["destaca"] is not None), None)
    if f:
        grupo = next((j for j, c in enumerate(f["cols"]) if c["type"] in ("text", "date") and not c["formula"] and 2 <= len({str(r[j]) for r in f["filas"]}) <= 10 and all(str(r[j]) for r in f["filas"])
                      and (len({str(r[j]) for r in f["filas"]}) < len(f["filas"]) or len(f["filas"]) <= 10)), None)
        if grupo is not None:
            j, a = f["destaca"], len(filas) + 2
            v, val = f["cols"][grupo]["name"], f["cols"][j]
            claves = list(dict.fromkeys(str(r[grupo]) for r in f["filas"]))
            hoja = _cita(f["hoja"])
            filas += [[], [v, val["name"]]]
            for k in claves:
                fila = len(filas) + 1
                fn = "SUMIF" if j in f["suma"] else "AVERAGEIF"
                filas.append([k, f"={fn}({hoja}!{_col(grupo)}4:{_col(grupo)}{f['fin']},A{fila},{hoja}!{_col(j)}4:{_col(j)}{f['fin']})"])
            fin = len(filas)
            h["charts"] = [{"kind": "line" if f["cols"][grupo]["type"] == "date" else "bar", "title": f"{val['name']} · {v}"[:120], "range": f"A{a}:B{fin}", "at": "D3"}]
            h["cf"] += [{"range": f"A{a}:B{a}", "op": "not_empty", "style": {"bold": True}}, {"range": f"B{a + 1}:B{fin}", "op": "bar"}]
    h["cols"] = [{"type": "auto"}, {"type": "auto", "format": elegido[0][2] if iguales and elegido[0][2] != "int" else "dec"}]
    h["rows"] = [[*r, *[""] * (8 - len(r))] for r in filas]
    return h


def _supuestos(w: tuple, sup: list[dict]) -> dict:
    filas = [[w[1]], [""], [w[4], w[3], "", w[5]]] + [[s["name"], s["value"], "%" if s["pct"] else s["unit"], s["note"]] for s in sup]
    return {"name": w[1], "columns": 6, "header_rows": 3, "freeze": {"rows": 3, "cols": 0}, "rows": [[*r, *[""] * (6 - len(r))] for r in filas],
            "cf": [{"range": "A3:D3", "op": "not_empty", "style": {"bold": True}}, {"range": f"B4:B{3 + len(sup)}", "op": "not_empty", "style": {"color": "#1D4ED8", "bold": True}}]}


def _sin_errores(content: dict) -> dict:
    from app.artifacts import sheet_engine as E
    for _ in range(4):                                                             # quitar una puede destapar otra que dependía de ella
        libro = E.evaluate_book(content)
        malas = [(si, r, c) for si, (s, v) in enumerate(zip(E.sheets_of(content), libro["sheets"], strict=True)) for r, fila in enumerate(s["rows"]) for c, x in enumerate(fila)
                 if isinstance(x, str) and x.startswith("=") and r < len(v["values"]) and c < len(v["values"][r]) and isinstance(v["values"][r][c], str) and v["values"][r][c].startswith("#")]
        if not malas:
            break
        for si, r, c in malas:
            content["sheets"][si]["rows"][r][c] = ""
    return content


async def build(job: Job, call: Call, phase, emit) -> Built:
    return await {"slides": slides, "docs": docs, "sheet": sheet}[job.kind](job, call, phase, emit)


__all__ = ["KINDS", "applies", "build", "integer"]
