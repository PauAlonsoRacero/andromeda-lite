"""whole_project_editor.py — cambios que afectan a TODO: el tono, el idioma, la paleta o el nivel de una presentación, un documento, una hoja entera.

Pedirle a un modelo local «devuelve la presentación completa traducida» acaba con diapositivas cortadas, diseños cambiados y cifras distintas. Aquí
el modelo no ve la estructura: recibe solo los textos, numerados y por tandas, y devuelve los mismos números reescritos. La estructura, los diseños,
los gráficos, las fórmulas y los colores no pueden cambiar porque nunca salen de aquí. Cada texto se comprueba al volver (mismas cifras, mismas
citas, tamaño razonable). La paleta no necesita modelo. Quien llama guarda el resultado en una sola revisión: la anterior queda para deshacer."""
from __future__ import annotations

import copy
import html
import re
from dataclasses import dataclass, field

KINDS = ("slides", "docs", "sheet", "design", "whiteboard", "data", "page")
BATCH_CHARS, BATCH_ITEMS = 2600, 22

# ── qué se pide ───────────────────────────────────────────────────────────────────────────────
_TODO = (r"tod[oa]s?|enter[oa]s?|complet[oa]s?|global\w*|en bloque|cada (?:diapositiva|apartado|secci[óo]n|p[áà]gina)|all|whole|entire|every(?:thing)?|throughout|across|tots?|tota|totes|sencer\w*|"
         r"alle[sn]?|ganze[nrs]?|gesamte[nrs]?|überall|tous|toutes?|tout|entière?|partout")
_PIEZA = (r"presentaci[óo]n?|presentació|diapositivas|slides|deck|documento?|document|informe|report|bericht|rapport|hoja|libro|full|llibre|workbook|spreadsheet|sheet|pizarra|pissarra|board|dise[ñn]o|disseny|design|cartel|"
          r"proyecto|projecte?|projekt|projet|panel|tauler|dashboard|p[áà]gina|web|texto?s?|text[es]?|contenido|contingut|content|inhalt|contenu|pr[äée]sentation|dokument")
_PARTE = (r"(?:diapositiva|slide|folie|p[áà]gina|apartado|secci[óo]n?|cap[íi]tulo|chapter|section|abschnitt|page) \d+|(?:primer|segund|tercer|[úu]ltim|first|second|third|last|letzte|erste|derni[èe]re?|premi[èe]re?)\w*|"
          r"(?:el|la|los|las|del|al|dels|els|du|des|dem|den|este|esta|estos|estas|ese|esa|the|this|that|these|der|die|das|dieser?|le|les|ce|cette|aquest|aquesta) (?:t[íi]tulos?|t[íi]tols?|titles?|subt[íi]tulos?|p[áa]rrafos?|paragraphs?|par[àa]grafs?|"
          r"tablas?|tables?|taul\w+|gr[áà]fic\w*|charts?|columnas?|columns?|filas?|rows?|celdas?|cells?|im[áa]gen\w*|images?|portada|cover|resumen|summary|frases?|sentences?|bot[óo]n\w*|button|nota\w*|notes?|bloque|block|lista|list|cita|quote)|"
          r"selecci\w+|selection")
_OTRA = r"añad\w*|agreg\w*|inserta\w*|borra\w*|elimina\w*|quita\w*|add|insert|remove|delete|afeg\w*|esborra\w*|hinzufüg\w*|füge|lösch\w*|entfern\w*|ajout\w*|supprim\w*|mueve|move|resum\w*|summari[sz]e|corrig\w*|fix"
_TRADUCE = r"trad[uú]\w*|translat\w*|übersetz\w*|tradui\w*|翻译|译成"
_IDIOMAS = {"es": r"espa[ñn]ol|castellano|castell[àa]|spanish|spanisch|espagnol|西班牙语", "ca": r"catal[áàa]n?|catalan|katalanisch|加泰罗尼亚语", "en": r"ingl[ée]s|angl[èe]s|english|englisch|anglais|英语|英文",
            "de": r"alem[áa]n|alemany|german|deutsch|allemand|德语|德文", "fr": r"franc[ée]s|franc[èe]s|french|franz[öo]sisch|fran[çc]ais|法语|法文", "zh": r"chino|xin[èe]s|chinese|chinesisch|chinois|mandar[íi]n|中文|汉语",
            "it": r"italian[oa]?|itali[àa]|italienisch|italien|意大利语", "pt": r"portugu[ée]s|portugu[èe]s|portuguese|portugiesisch|portugais|葡萄牙语", "gl": r"gallego|gallec|galician|galego", "eu": r"euskera|vasco|basc|basque",
            "nl": r"neerland[ée]s|holand[ée]s|dutch|niederl[äa]ndisch|n[ée]erlandais", "pl": r"polaco|polon[èe]s|polish|polnisch|polonais", "ja": r"japon[ée]s|japon[èe]s|japanese|japanisch|japonais|日语", "ar": r"[áa]rabe|[àa]rab|arabic|arabisch|阿拉伯语",
            "ru": r"ruso|rus|russian|russisch|russe|俄语", "ro": r"rumano|roman[èe]s|romanian|rum[äa]nisch|roumain"}
_NIVEL = (r"ejecutiv\w*|executi\w*|directiv[oa]s?|direcci[óo]n?|comit[ée]|consejo|c-?level|board-level|gerencia|vorstand\w*|direction|principiant\w*|beginners?|novat[oa]s?|t[ée]cnic[oa]s?|t[èe]cnic\w*|technical|technisch\w*|technique|"
          r"expert[oa]s?|experts?|divulgativ\w*|para ni[ñn]os|for (?:kids|children)|m[áa]s (?:sencill|simple|f[áa]cil)\w*|simplif\w*|simpler|plain|einfacher|vereinfach\w*|plus simple|高管|简单")
_TONO = (r"tono?s?|to|tone|ton|voz|voice|formal\w*|formell\w*|informal\w*|förmlich\w*|cercan\w*|proper\w*|friendly|friendlier|casual|freundlich\w*|amical\w*|profesional\w*|professional\w*|professionell\w*|professionnel\w*|persuasiv\w*|convincente|directo|direct|"
         r"tut[eé]\w*|de t[úu]|de usted|de vost[èe]|siezen|duzen|vouvoy\w*|tutoy\w*|corporativ\w*|serio|语气|正式")
_PALETA = r"paletas?|palettes?|colou?rs?|color(?:es)?|colors|tema|theme|tem[àa]tica|estilo visual|esquema de color\w*|farb\w*|thema|couleurs?|th[èe]me|配色|颜色|主题"
_TONOS = {"#1d4ed8": r"azul\w*|blau|blava|blaves|blue|bleue?s?|蓝", "#15803d": r"verdes?|verd|verda|green|grüne?|verte?s?|绿", "#b91c1c": r"roj[oa]s?|vermell\w*|red|rote?|rouges?|红", "#c2410c": r"naranjas?|taronja|orange|橙", "#7c3aed": r"morad[oa]s?|violeta|lila|p[úu]rpura|purple|violet\w*|lil[ae]|紫",
          "#be185d": r"rosas?|fucsia|pink|roses?|粉", "#a16207": r"amarill[oa]s?|dorad[oa]s?|grog\w*|groc|daurat|yellow|gold\w*|gelb\w*|jaunes?|dor[ée]e?s?|黄|金", "#0f766e": r"turquesa|teal|turquoise|türkis\w*|cian|cyan|青",
          "#7f1d1d": r"granates?|burdeos|maroon|burgundy|bordeaux", "#334155": r"gris(?:es)?|gray|grey|grau\w*|grise?s?|灰"}
_OSCURO = r"oscur[oa]s?|fosc\w*|dark|dunkl?\w*|sombre|negr[oa]s?|black|schwarz\w*|深色|暗色"
_CLARO = r"clar[oa]s?|light|hell\w*|claire?s?|blanc[oa]?s?|white|浅色|亮色"


def _w(pat: str, t: str) -> bool:
    return bool(re.search(rf"(?<!\w)(?:{pat})(?!\w)", t, re.I))


def _zh(pat: str, t: str) -> bool:
    """El chino no separa palabras: `(?!\\w)` no vale; se buscan solo las alternativas chinas."""
    zh = [p for p in re.split(r"\|", pat) if re.search(r"[\u4e00-\u9fff]", p)]
    return any(p in t for p in zh)


@dataclass
class Change:
    axes: tuple[str, ...]                             # language | tone | level | palette
    ask: str
    lang: str = ""                                    # idioma de destino
    palette: dict = field(default_factory=dict)       # {theme?, primary?, dark?}

    @property
    def rewrites(self) -> bool:
        return bool(set(self.axes) - {"palette"})


def language(ask: str) -> str:
    """El idioma al que se quiere llevar: el que va detrás de «al», «to», «ins»…; si solo se nombra uno, ese."""
    for cod, pat in _IDIOMAS.items():
        if re.search(rf"(?<!\w)(?:al|a l['’]|a|en|to|into|in|ins|auf|en|au|vers le)\s*(?:el |la )?(?:{pat})(?!\w)", ask, re.I) or any(x in ask for x in re.findall(r"[\u4e00-\u9fff]+", pat)):
            return cod
    return next((cod for cod, pat in _IDIOMAS.items() if _w(pat, ask)), "")


def palette(ask: str, themes: list[dict]) -> dict:
    """Lo que se dice de los colores, sin modelo: un tema por su nombre, un color, #rrggbb, claro u oscuro."""
    out: dict = {}
    t = ask.casefold()
    tema = next((x["id"] for x in themes if x["id"] in t or x["name"].casefold() in t or x["id"].replace("_", " ") in t), "")
    if tema:
        out["theme"] = tema
    if m := re.search(r"#[0-9a-f]{6}(?![0-9a-f])", ask, re.I):
        out["primary"] = m.group(0).lower()
    else:
        c = next((c for c, pat in _TONOS.items() if _w(pat, ask) or _zh(pat, ask)), "")
        if c:
            out["primary"] = c
    if _w(_OSCURO, ask) or _zh(_OSCURO, ask):
        out["dark"] = True
    elif _w(_CLARO, ask) or _zh(_CLARO, ask):
        out["dark"] = False
    if not out and _w(r"ejecutiv\w*|executive|corporativ\w*|corporate|sobri[oa]|serio|serious", ask):
        out["theme"] = next((x["id"] for x in themes if x["id"] == "executive_dark"), "")
    return {k: v for k, v in out.items() if v != ""}


def detect(ask: str, themes: list[dict] = ()) -> Change | None:             # type: ignore[assignment]
    """¿Es un cambio de todo el proyecto? Solo si se dice a qué afecta (todo, la presentación…) o no se nombra ninguna parte, y no se pide además otra cosa."""
    t = " ".join(ask.split())
    if not t or len(t) > 600:
        return None
    todo = _w(_TODO, t) or any(x in t for x in ("全部", "所有", "整个"))
    sobre_todo = todo and (_w(_PIEZA, t) or len(t) < 80)
    if _w(_OTRA, t) or (_w(_PARTE, t) and not sobre_todo) or re.search(r"(?<!\w)(?:diapositiva|slide|folie|p[áà]gina|page|apartado|secci[óo]n|section) \d", t, re.I):
        return None
    if re.match(r"\s*[¿(]?(?:qu[ée]|cu[áa]l|c[óo]mo|por qu[ée]|what|which|how|why|is|are|was|wie|warum|quel|comment|pourquoi)(?!\w)", t, re.I):
        return None
    if re.match(r"\s*(?:por favor,? |please |si us plau,? )?(?:crea\w*|cr[ée]e\w*|un[ao]?|an?|eine?|une|haz(?:me)? un\w*|genera\w*|escribe un\w*|redacta un\w*|prepara un\w*|make an?|create|write an?|generate|draft|build|fes(?:-me)? un\w*|erstell\w*|schreib\w*(?!.*\bum\b\W*$)|r[ée]dige|创建|生成|制作|写)(?!\w)", t, re.I):
        return None
    ejes = []
    destino = language(t) if _w(_TRADUCE, t) or _zh(_TRADUCE, t) or re.match(r".{0,60}(?<!\w)(?:en|in|al|to|a l['’]|auf)\s*\w+\W*$", t, re.I) else ""
    traduce = bool(destino) and (_w(_TRADUCE, t) or _zh(_TRADUCE, t) or todo or _w(r"pon\w*|pasa\w*|cambia\w*|put|turn|change|make|mets|passe", t))
    if traduce:
        ejes.append("language")
    paleta = _w(_PALETA, t) or _zh(_PALETA, t)
    colores = palette(t, list(themes)) if paleta else {}
    if paleta:
        ejes.append("palette")
    if (_w(_NIVEL, t) and _w(r"m[áa]s|menos|more|less|m[ée]s|menys|plus|moins|mehr|weniger|para|per|for|für|pour|nivel|nivell|level|niveau|simplif\w*|vereinfach\w*|adapt\w*|einfacher|simpler|" + _TODO, t)) or _zh(_NIVEL, t):
        if not (paleta and not _w(_TONO + "|nivel|level|niveau|nivell|texto?s?|lenguaje|language", t)):
            ejes.append("level")
    sin_nivel = re.sub(rf"(?<!\w)(?:{_NIVEL})(?!\w)", " ", t, flags=re.I)
    if _w(r"tono|tone|voz|voice|formal\w*|formell\w*|informal\w*|förmlich\w*|friendl\w*|casual|cercan\w*|proper\w*|persuasiv\w*|tut[eé]\w*|de usted|de vost[èe]|siezen|duzen|freundlich\w*|vouvoy\w*|tutoy\w*", sin_nivel) or _zh(_TONO, t) \
            or (_w(_TONO, sin_nivel) and _w(r"m[áa]s|more|m[ée]s|plus|mehr|menos|less|haz\w*|make|ponl\w*|cambia\w*|change", t) and not paleta):
        ejes.append("tone")
    if not ejes or (not sobre_todo and not _w(_PIEZA, t) and len(t) > 90):
        return None
    return Change(tuple(ejes), t, destino if traduce else "", colores)


# ── qué textos hay ────────────────────────────────────────────────────────────────────────────
_NO_TEXTO = {"slides": {"layout", "id", "image", "image_ref", "icon", "kind"}, "docs": {"id", "type", "tone", "kind", "image", "image_ref", "src", "asset", "level", "language", "url", "align"}}
_FIJO = re.compile(r"https?://\S+|\{\{?\w+\}?\}|\[[^\[\]\n]{1,160}(?:![^\[\]\n]{1,60}| p\.\d{1,4}| §\d{1,4})\]|\[DuckDB\]")
_TROZOS_HTML = re.compile(r"(?is)(<script\b.*?</script\s*>|<style\b.*?</style\s*>|<!--.*?-->|<[^>]+>)")


@dataclass
class Text:
    path: tuple                                       # camino hasta el texto dentro del contenido
    section: int
    text: str


def _leaves(v, path: tuple, skip: set[str]):
    if isinstance(v, str):
        if re.search(r"[^\W\d_]{2}", v):
            yield path, v
    elif isinstance(v, dict):
        for k, x in v.items():
            if k not in skip:
                yield from _leaves(x, (*path, k), skip)
    elif isinstance(v, list):
        for i, x in enumerate(v):
            yield from _leaves(x, (*path, i), skip)


def texts(kind: str, c: dict) -> list[Text]:
    """Todos los textos que se leen, en orden. No salen fórmulas, código, opciones de lista ni celdas de las que depende una fórmula."""
    out: list[Text] = []
    if kind == "slides":
        out += [Text(("title",), 0, c["title"])] if re.search(r"[^\W\d_]{2}", str(c.get("title") or "")) else []
        for i, s in enumerate(c.get("slides") or []):
            out += [Text(p, i, t) for p, t in _leaves(s, ("slides", i), _NO_TEXTO["slides"])]
    elif kind == "docs":
        out += [Text((k,), 0, c[k]) for k in ("title", "subtitle") if isinstance(c.get(k), str) and re.search(r"[^\W\d_]{2}", c[k])]
        out += [Text(p, 0, t) for p, t in _leaves(c.get("cover") if isinstance(c.get("cover"), dict) else {}, ("cover",), _NO_TEXTO["docs"])]
        for i, b in enumerate(c.get("blocks") or []):
            if b.get("type") not in ("code", "image", "toc", "page_break"):
                out += [Text(p, i, t) for p, t in _leaves({k: b[k] for k in ("text", "title", "items", "header", "rows", "chart", "caption") if k in b}, ("blocks", i), _NO_TEXTO["docs"])]
    elif kind == "sheet":
        hojas = c["sheets"] if "sheets" in c else [c]
        ligados = {x for s in hojas for r in s.get("rows") or [] for f in r if isinstance(f, str) and f.startswith("=") for x in re.findall(r'"([^"]+)"', f)}
        for i, s in enumerate(hojas):
            fijas = {j for j, k in enumerate(s.get("cols") or []) if (k or {}).get("type") in ("select", "date", "checkbox", "boolean")}
            pre = ("sheets", i) if "sheets" in c else ()
            for r, fila in enumerate(s.get("rows") or []):
                for j, x in enumerate(fila):
                    if isinstance(x, str) and not x.startswith("=") and re.search(r"[^\W\d_]{2}", x) and x not in ligados and (j not in fijas or r < int(s.get("header_rows") or 0)):
                        out.append(Text((*pre, "rows", r, j), i, x))
            out += [Text((*pre, "charts", n, "title"), i, g["title"]) for n, g in enumerate(s.get("charts") or []) if g.get("title")]
    elif kind == "design":
        for i, b in enumerate(c.get("artboards") or []):
            if b.get("layers"):
                out += [Text(("artboards", i, "layers", j, "text"), i, ly["text"]) for j, ly in enumerate(b["layers"]) if isinstance(ly.get("text"), str) and re.search(r"[^\W\d_]{2}", ly["text"])]
            else:
                out += _html(b.get("source"), ("artboards", i, "source"), i)
    elif kind == "whiteboard":
        for lista, clave in (("nodes", "text"), ("edges", "label")):
            out += [Text((lista, i, clave), 0, n[clave]) for i, n in enumerate(c.get(lista) or []) if isinstance(n.get(clave), str) and re.search(r"[^\W\d_]{2}", n[clave])]
    elif kind == "data":
        out += [Text(("widgets", i, k), i, w[k]) for i, w in enumerate(c.get("widgets") or []) for k in ("title", "text") if isinstance(w.get(k), str) and re.search(r"[^\W\d_]{2}", w[k])]
    elif kind == "page":
        out += _html(c.get("html"), ("html",), 0)
    return out


def _html(src, path: tuple, sec: int) -> list[Text]:
    return [Text((*path, f"#{i}"), sec, html.unescape(t).strip()) for i, t in enumerate(_TROZOS_HTML.split(str(src or ""))) if i % 2 == 0 and re.search(r"[^\W\d_]{2}", html.unescape(t))]


def apply(kind: str, c: dict, new: dict[tuple, str], *, lang: str = "") -> dict:
    """El contenido con esos textos cambiados y NADA más: mismas claves, mismos diseños, mismos datos."""
    out = copy.deepcopy(c)
    trozos: dict[tuple, dict[int, str]] = {}
    for path, t in new.items():
        if isinstance(path[-1], str) and path[-1].startswith("#"):
            trozos.setdefault(path[:-1], {})[int(path[-1][1:])] = t
            continue
        d = out
        for k in path[:-1]:
            d = d[k]
        d[path[-1]] = t
    for path, cambios in trozos.items():
        d = out
        for k in path[:-1]:
            d = d[k]
        ps = _TROZOS_HTML.split(d[path[-1]])
        for i, t in cambios.items():
            v = ps[i]
            ps[i] = v[:len(v) - len(v.lstrip())] + html.escape(t, quote=False) + v[len(v.rstrip()):]
        d[path[-1]] = "".join(ps)
    if lang and ("lang" in c or kind in ("slides", "docs")):
        out["lang"] = lang
    return out


# ── hablar con el modelo ──────────────────────────────────────────────────────────────────────
def batches(items: list[Text], chars: int = BATCH_CHARS, n: int = BATCH_ITEMS) -> list[list[Text]]:
    """Tandas que no parten una sección si cabe entera."""
    out: list[list[Text]] = []
    for t in items:
        u = out[-1] if out else None
        lleno = u and (len(u) >= n or sum(len(x.text) for x in u) + len(t.text) > chars)
        otra = u and u[-1].section != t.section and sum(len(x.text) for x in u) + sum(len(x.text) for x in items if x.section == t.section) > chars
        if u is None or lleno or otra:
            out.append([t])
        else:
            u.append(t)
    return out


_COMO = {"language": "Tradúcelos a «{lang}» con naturalidad, como los escribiría una persona nativa. Los nombres propios y las marcas no se traducen.",
         "tone": "Cambia el tono como se pide, en todos por igual y sin cambiar de idioma.",
         "level": "Adapta el nivel al público que se pide, en todos por igual y sin cambiar de idioma: el vocabulario, lo que se da por sabido y lo que se destaca."}
NAMES = {"es": "español", "ca": "català", "en": "English", "de": "Deutsch", "fr": "français", "zh": "简体中文", "it": "italiano", "pt": "português", "gl": "galego", "eu": "euskara", "nl": "Nederlands", "pl": "polski", "ja": "日本語", "ar": "العربية",
         "ru": "русский", "ro": "română"}


def order(ch: Change, n: int, glossary: list[tuple[str, str]] = ()) -> str:             # type: ignore[assignment]
    hacer = " ".join(_COMO[a].format(lang=NAMES.get(ch.lang, ch.lang)) for a in ch.axes if a in _COMO)
    memoria = ("\nAsí se han escrito ya otros textos del mismo proyecto; usa los mismos términos:\n" + "\n".join(f"- {a} → {b}" for a, b in glossary[:10])) if glossary else ""
    return (f"Reescribe {n} textos de un mismo proyecto. PETICIÓN: {ch.ask}\n{hacer}\nCada texto conserva sus cifras, sus nombres, su formato (negritas, viñetas) y lo que va entre corchetes; tiene una longitud parecida o menor, "
            f"porque va en el mismo hueco. No añadas ideas ni unas dos textos en uno.{memoria}\nDevuelve JSON con las mismas claves, t1 a t{n}.")


def schema(n: int) -> dict:
    ks = [f"t{i}" for i in range(1, n + 1)]
    return {"type": "object", "properties": {k: {"type": "string"} for k in ks}, "required": ks}


def _digits(t: str) -> list[str]:
    return sorted(re.sub(r"\D", "", x) for x in re.findall(r"\d+(?:[.,\u202f\u00a0]\d+)*", _FIJO.sub("", t)))


def problem(old: str, new, ch: Change) -> str:
    """Por qué un texto reescrito no vale; '' si vale."""
    if not isinstance(new, str) or not new.strip():
        return "está vacío"
    a, b = _digits(old), _digits(new)
    if a != b and not ("level" in ch.axes and all(x in a for x in b)):
        return "cambian las cifras"
    if sorted(_FIJO.findall(old)) != sorted(_FIJO.findall(new)):
        return "faltan enlaces o citas entre corchetes"
    if len(new) > max(60, len(old) * (1.9 if "language" in ch.axes else 1.6)):
        return "es mucho más largo que el original"
    if "language" in ch.axes and new.strip() == old.strip() and len(old.split()) > 5:
        return "sigue en el idioma original"
    return ""


def clean(old: str, new: str) -> str:
    """Sin las comillas ni los saltos que añaden algunos modelos y que el original no tenía."""
    n = new.strip()
    if len(n) > 2 and n[0] in "\"«“" and n[-1] in "\"»”" and old.strip()[:1] not in "\"«“":
        n = n[1:-1].strip()
    return n if "\n" in old else " ".join(n.split())


def check_batch(batch: list[Text], got: dict, ch: Change) -> tuple[dict[tuple, str], list[tuple[Text, str]]]:
    """({camino: texto bueno}, [(texto, por qué no vale)])."""
    buenos, malos = {}, []
    for i, t in enumerate(batch, 1):
        v = got.get(f"t{i}")
        if why := problem(t.text, v, ch):
            malos.append((t, why))
        else:
            buenos[t.path] = clean(t.text, v)
    return buenos, malos


def same_shape(a, b) -> bool:
    """¿La estructura es idéntica? Mismas claves, mismos tamaños y mismos tipos; solo cambian textos."""
    if isinstance(a, dict):
        return isinstance(b, dict) and a.keys() == b.keys() and all(same_shape(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return isinstance(b, list) and len(a) == len(b) and all(same_shape(x, y) for x, y in zip(a, b, strict=True))
    return isinstance(b, str) if isinstance(a, str) else a == b
