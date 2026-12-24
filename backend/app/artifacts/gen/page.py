"""page.py — generación de páginas. El modelo escribe HTML normal, como para cualquier web; aquí se adapta a lo que admite el entorno
(un solo archivo, sin red, sin manejadores en línea) y se comprueba con `page_kind.validate_html`, que NO se relaja."""
from __future__ import annotations

import re

from lxml import etree
from lxml import html as lh

from app.artifacts import page_kind as pk
from app.artifacts.gen.base import Built, GenError, Job, Prompt, Retry, one_line

TOKENS = 9000
EDIT_TOKENS = 4000                                      # solo los fragmentos que cambian: deja sitio a la página en el contexto
_FENCE = re.compile(r"```[ \t]*([A-Za-z]*)[^\n]*\n(.*?)(?:```|\Z)", re.S)
_EDIT = re.compile(r"<{5,}([^\n]*)\n(.*?)\n?={5,}[^\n]*\n(.*?)\n?>{5,}", re.S)
_TAG = re.compile(r"<(?:!doctype|html|head|body|main|div|section|header|style|h1|article|svg|canvas|nav|p|table|ul)\b", re.I)
_DROP = {"meta", "link", "base", "noscript", "iframe", "object", "embed", "audio", "video", "source", "track", "template", "param",
         "filter", "clippath", "mask", "use", "symbol", "animate", "animatetransform", "foreignobject", "marker", "pattern"}
_INLINE = {"mark", "time", "sup", "sub", "kbd", "abbr", "cite", "q", "s", "del", "ins", "var", "samp", "dfn", "bdi", "wbr", "output", "font", "legend", "center"}
_INPUTS = {"password": "text", "tel": "text", "url": "text", "submit": "button", "reset": "button", "file": "button", "time": "text",
           "datetime-local": "date", "month": "date", "week": "date", "image": "button"}
_CDN = re.compile(r"tailwind|bootstrap|jquery|react|vue|chart\.?js|d3|alpine|three|gsap|lodash|swiper|font-?awesome", re.I)
_MEM = ("var memoria=(function(){var d={};return{getItem:function(k){return Object.prototype.hasOwnProperty.call(d,k)?d[k]:null},"
        "setItem:function(k,v){d[k]=String(v)},removeItem:function(k){delete d[k]},clear:function(){d={}}}})();\n")
_FORM = ("document.querySelectorAll('[data-form]').forEach(function(f){var enviar=function(){f.dispatchEvent(new Event('submit',{cancelable:true}))};"
         "f.addEventListener('click',function(e){var b=e.target.closest('[data-submit]');if(b&&f.contains(b))enviar()});"
         "f.addEventListener('keydown',function(e){if(e.key==='Enter'&&e.target.tagName==='INPUT')enviar()})});")

RULES = (
    "Normas del entorno (la página se ve aquí mismo, sin conexión):\n"
    "- Un solo archivo HTML con su <style> y, si hace falta, un <script> clásico al final. Sin bibliotecas, CDN, fuentes ni imágenes externas: "
    "dibuja con CSS, SVG o canvas y usa las fuentes del sistema.\n"
    "- En JavaScript usa addEventListener, createElement, textContent, append y replaceChildren. No uses innerHTML, fetch, localStorage, eval, "
    "window.open ni location. No llames «parent» ni «top» a una variable.\n"
    "- Sin <form>: usa <div> y botones con type=\"button\". Los enlaces apuntan a #secciones de la propia página.\n"
    "- Diseño cuidado y actual: buena jerarquía, espacio, contraste suficiente, adaptable a móvil y escritorio. Textos reales y concretos, nada de «Lorem ipsum»."
)


def prompt(job: Job) -> Prompt:
    actual = str(job.content.get("html") or "")
    if job.mode == "create":
        return Prompt("Crea la página web completa que se pide.\n" + RULES + "\nDevuelve SOLO el código, en un único bloque ```html.", TOKENS)
    if len(actual) > job.limit:
        raise GenError("too_big")
    if job.extra.get("whole"):
        return Prompt("Modifica la página como se pide y conserva todo lo demás igual.\n" + RULES
                      + "\nDevuelve la página ENTERA ya modificada, en un único bloque ```html.", TOKENS, data=actual)
    return Prompt("Modifica la página como se pide sin tocar lo demás.\n" + RULES + "\n"
                  "Responde SOLO con los cambios, lo más cortos posible (una o dos líneas de código cada uno), así:\n"
                  "<<<<<<< ANTES\ncopia EXACTA de un trozo que sale una sola vez en la página\n=======\nlo que lo sustituye\n>>>>>>> DESPUES\n"
                  "Para cambiar algo que se repite (un color, un nombre), un solo bloque por valor, que se aplica en todos los sitios:\n"
                  "<<<<<<< TODAS\n#0055aa\n=======\n#157347\n>>>>>>> DESPUES\n"
                  "Para añadir algo, repite en la parte de abajo la línea tras la que va. No devuelvas la página entera, salvo que se pida rehacerla del todo.", EDIT_TOKENS, data=actual)


def extract(text: str) -> str:
    """El HTML de la respuesta: el bloque ```html (y ```css / ```js si vienen aparte) o el marcado suelto. Sin marcado: `Retry`."""
    html, css, js = [], [], []
    for lang, cuerpo in _FENCE.findall(text or ""):
        lang = lang.lower()
        if lang == "css":
            css.append(cuerpo)
        elif lang in ("js", "javascript"):
            js.append(cuerpo)
        elif _TAG.search(cuerpo):
            html.append(cuerpo)
    base = max(html, key=len) if html else ""
    if not base:
        suelto = _FENCE.sub("", text or "")
        m = _TAG.search(suelto)
        base = suelto[m.start():suelto.rfind(">") + 1] if m else ""
    if not base.strip():
        raise Retry("No has devuelto código, solo texto. No expliques ni planifiques: devuelve la página HTML completa en un bloque ```html.")
    return base + "".join(f"<style>{c}</style>" for c in css) + "".join(f"<script>{j}</script>" for j in js)


def _name(el) -> str:
    return etree.QName(el).localname.lower() if isinstance(el.tag, str) else ""


def _remove(el) -> None:
    """Quita el elemento y conserva el texto que lo sigue."""
    padre = el.getparent()
    if padre is None:
        return
    if el.tail:
        prev = el.getprevious()
        if prev is not None:
            prev.tail = (prev.tail or "") + el.tail
        else:
            padre.text = (padre.text or "") + el.tail
    padre.remove(el)


def _css(t: str) -> str:
    t = re.sub(r"@import[^;]*;?", "", t or "", flags=re.I)
    t = re.sub(r"@font-face\s*\{[^}]*\}", "", t, flags=re.I)
    t = re.sub(r"(?:-moz-binding|behavior)\s*:[^;}]*;?", "", t, flags=re.I)
    return re.sub(r"url\(\s*(['\"]?)(?!data:image/|#)[^)]*\)", "none", t, flags=re.I)


def _js(t: str) -> str:
    """Equivalencias seguras y exactas; lo que no la tiene se devuelve al modelo como error."""
    t = re.sub(r"\.innerHTML\s*=\s*(['\"`])((?:(?!\1)[^<\\$])*)\1", r".textContent = \1\2\1", t)
    if re.search(r"\b(?:localStorage|sessionStorage)\b", t):
        t = _MEM + re.sub(r"\b(?:window\s*\.\s*)?(?:localStorage|sessionStorage)\b", "memoria", t)
    return t


def normalize(source: str) -> tuple[str, str, list[str]]:
    """(html admisible, título, bibliotecas externas que usaba). No valida: eso lo hace `page_kind`."""
    source = re.sub(r"<!--.*?-->", "", source.replace("\x00", ""), flags=re.S)
    if source.strip() and not re.search(r"<(?:html|head|body)\b", source, re.I):
        source = f"<html><body>{source}</body></html>"                  # lo ya guardado no lleva <body>: sin él, lxml mete <header> en la cabecera
    try:
        doc = lh.document_fromstring(source)
    except (etree.ParserError, etree.XMLSyntaxError, ValueError) as exc:
        raise Retry("El HTML está vacío o mal formado. Devuelve la página completa en un bloque ```html.") from exc
    title = one_line(doc.findtext(".//title") or "", 80)
    libs: list[str] = []
    for el in list(doc.iter()):
        if not isinstance(el.tag, str):
            if el.getparent() is not None:
                _remove(el)
            continue
        ref = str(el.get("src") or el.get("href") or "")
        if _name(el) in ("script", "link") and _CDN.search(ref):
            libs.append(ref[:100])
    head, body = doc.find("head"), doc.find("body")
    if body is None:
        raise Retry("La página no tiene contenido. Devuelve la página completa en un bloque ```html.")
    raiz = lh.fragment_fromstring("<div></div>")
    for k in ("class", "style", "id"):
        if body.get(k):
            raiz.set(k, body.get(k))
    raiz.text = body.text
    for el in ([e for e in head if _name(e) == "style"] if head is not None else []):
        el.tail = None
        raiz.append(el)
    if len(raiz):                                                     # el texto suelto del cuerpo va detrás de los estilos
        raiz[-1].tail, raiz.text = raiz.text, None
    for el in list(body):
        raiz.append(el)
    for el in ([e for e in head if _name(e) == "script"] if head is not None else []):
        el.tail = None
        raiz.append(el)
    eventos: list[str] = []
    forms = False
    for el in list(raiz.iter()):
        tag = _name(el)
        if not tag or (el is not raiz and el.getparent() is None):
            continue
        if tag in _DROP or (tag == "title" and not any(_name(a) == "svg" for a in el.iterancestors())):
            _remove(el)
            continue
        if tag == "script":
            tipo = (el.get("type") or "").lower()
            if el.get("src"):
                _remove(el)
                continue
            for k in list(el.attrib):
                del el.attrib[k]
            if tipo in ("application/json", "application/ld+json"):
                el.set("type", tipo)
            else:
                el.text = _js(el.text or "")
            continue
        if tag == "style":
            for k in list(el.attrib):
                del el.attrib[k]
            el.text = _css(el.text or "")
            continue
        if tag == "form":
            forms = True
            el.tag = "div"
            el.set("data-form", "1")
        elif tag == "button" and (el.get("type") or "submit").lower() == "submit" and any(a.get("data-form") for a in el.iterancestors()):
            el.set("data-submit", "1")
        elif tag == "img" and not pk._IMG.match(str(el.get("src") or "")):
            alt = el.get("alt") or ""                               # hueco con la forma de la imagen, sin pedir nada a la red
            clase, estilo = el.get("class"), el.get("style") or ""
            el.tag = "div"
            el.attrib.clear()
            el.set("role", "img")
            el.set("aria-label", alt[:200] or "imagen")
            if clase:
                el.set("class", clase)
            el.set("style", "min-height:140px;background:linear-gradient(135deg,#c9d3e6,#e8d9d2);" + estilo)
        elif tag not in pk.TAGS and el is not raiz:
            el.tag = "span" if tag in _INLINE else "div"
        tag = _name(el)
        for k in list(el.attrib):
            v, n = str(el.attrib[k]), k.lower()
            if k.startswith("{"):
                del el.attrib[k]
            elif n.startswith("on") and n[2:].isalpha():
                del el.attrib[k]
                if v.strip():
                    marca = el.get("data-ev") or str(len(eventos) + 1)
                    el.set("data-ev", marca)
                    eventos.append(f"document.querySelector('[data-ev=\"{marca}\"]').addEventListener('{n[2:]}',function(event){{{_js(v)}}});")
            elif not pk._ATTR.match(n):
                del el.attrib[k]
            elif n == "href" and not v.startswith("#"):
                el.set(k, "#")
            elif n == "src" and not pk._IMG.match(v):
                del el.attrib[k]
            elif n == "style":
                el.set(k, _css(v))
            elif n == "type" and tag == "input":
                t = _INPUTS.get(v.lower(), v.lower())
                if v.lower() == "submit" and any(a.get("data-form") for a in el.iterancestors()):
                    el.set("data-submit", "1")
                el.set(k, t if t in pk._INPUT_TYPES else "text")
            elif n == "xmlns" and v != "http://www.w3.org/2000/svg":
                del el.attrib[k]
    for codigo in (_FORM if forms else "", "\n".join(eventos)):
        if codigo:
            s = etree.SubElement(raiz, "script")
            s.text = codigo
    if raiz.attrib:
        out = lh.tostring(raiz, encoding="unicode")
    else:
        out = (raiz.text or "") + "".join(lh.tostring(c, encoding="unicode") for c in raiz)
    return out.strip(), title, libs


def _without_scripts(html: str) -> str:
    root = pk.parse(html)
    for el in list(root.iter("script")):
        if (el.get("type") or "").lower() not in ("application/json", "application/ld+json") and pk.script_problems(el.text or ""):
            _remove(el)
    return (root.text or "") + "".join(lh.tostring(c, encoding="unicode") for c in root)


def _visible(html: str) -> bool:
    root = pk.parse(html)
    if any(_name(e) in ("canvas", "svg", "button", "input", "textarea") for e in root.iter()):
        return True
    return len(" ".join(t for e in root.iter() if _name(e) not in ("style", "script", "") for t in (e.text or "", e.tail or "")).split()) >= 3


def apply_edits(actual: str, text: str) -> str | None:
    """La página con los cambios ANTES/DESPUES. None si la respuesta no trae ninguno. `Retry` si un fragmento no está en la página."""
    pares = _EDIT.findall(text or "")
    if not pares:
        return None
    for marca, antes, despues in pares:
        antes, despues = antes.strip("\n"), despues.strip("\n")
        if not antes.strip():
            raise Retry("Un cambio no dice qué fragmento sustituye. Devuelve la página entera modificada en un bloque ```html.")
        if "TODAS" in marca.upper() and antes in actual:
            # Un valor suelto no se cambia dentro de otro mayor: «#15a» no toca «#15a0f0».
            borde = (r"(?<!\w)" if re.match(r"\w", antes) else "", r"(?!\w)" if re.search(r"\w$", antes) else "")
            actual = re.sub(borde[0] + re.escape(antes) + borde[1], lambda _m, d=despues: d, actual, flags=re.I)
            continue
        if actual.count(antes) == 1:
            actual = actual.replace(antes, despues, 1)
            continue
        flexible = r"\s*".join(re.escape(p) for p in re.findall(r"\w+|[^\w\s]", antes))    # mismo código con otros espacios
        hallados = list(re.finditer(flexible, actual)) if len(antes) <= 4000 else []
        if len(hallados) != 1:
            raise Retry("El fragmento «" + one_line(antes, 80) + "» " + ("no está en la página" if not hallados else "aparece varias veces")
                        + ". Copia el fragmento exacto de la página, más corto, o usa «TODAS» si se repite.")
        actual = actual[:hallados[0].start()] + despues + actual[hallados[0].end():]
    return actual


def build(job: Job, text: str, truncated: bool) -> Built:
    actual = str(job.content.get("html") or "")
    notas: list[dict] = []
    fuente = None
    if job.mode == "edit":
        try:
            fuente = apply_edits(actual, text)
        except Retry:
            job.extra["whole"] = bool(job.extra.get("fallo"))           # primero otro intento corto; rehacerla entera es lo más lento
            job.extra["fallo"] = True
            raise
    if fuente is None:
        if truncated and (not job.final or job.mode == "edit"):         # una edición cortada borraría el final de la página
            raise Retry("La página era demasiado larga y se cortó. Devuélvela completa y más breve: menos secciones y CSS más compacto.")
        fuente = extract(text)
    html, title, libs = normalize(fuente)
    if libs and not job.final:
        raise Retry("La página depende de bibliotecas externas que aquí no se cargan (" + ", ".join(libs[:3]) + "). Reescríbela con tu propio CSS y JavaScript.")
    probs = pk.validate_html(html)
    if probs and job.final and all(p.startswith("script: ") for p in probs):
        html = _without_scripts(html)
        notas.append({"code": "script_removed", "detail": "; ".join(p[8:] for p in probs)})
        probs = pk.validate_html(html)
    if probs:
        raise Retry("La página no se puede mostrar en este entorno por: " + "; ".join(probs) + ". Corrige eso y devuelve la página entera en un bloque ```html.")
    if not _visible(html):
        raise Retry("La página no muestra nada. Devuelve la página completa, con su contenido, en un bloque ```html.")
    if job.mode == "edit" and html == actual:
        raise Retry("Has devuelto la página sin ningún cambio. Aplica lo que se pide.")
    nuevo = {**job.content, "html": html}
    if "Andromeda.complete" in html:
        nuevo["llm"] = True
    return Built(nuevo, title=title, counts={"chars": len(html)}, notes=notas)
