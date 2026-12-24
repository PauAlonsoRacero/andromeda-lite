"""page_kind.py — ART2-023: núcleo del tipo `page` (página interactiva de un solo archivo, sin backend ni red).

Defensa en capas, de fuera a dentro:
  1. Cabecera CSP por respuesta (`core/preview_csp.page_csp`): `sandbox allow-scripts` SIN allow-same-origin/top-navigation/popups/downloads/forms,
     `default-src 'none'`, `connect-src 'none'`, scripts SOLO con nonce de la petición.
  2. Validación en el límite (`validate_html`): se RECHAZA (no se «limpia») todo recurso externo, navegación, formularios, manejadores on*, iframes…
  3. Lo que se sirve es el árbol YA VALIDADO re-serializado (no el texto original): sin diferencias de análisis entre validar y mostrar.
  4. Escaneo de las APIs de red/navegación en los scripts: defensa en profundidad (la barrera real es 1; un escaneo textual no es una frontera).
Las descargas las media el anfitrión (`Andromeda.download` → postMessage → ruta del servidor, que exige la capacidad declarada en `downloads`).
"""
from __future__ import annotations

import re
from html import escape

from lxml import etree
from lxml import html as lh

MAX_HTML = 1_000_000          # más estricto que los 16 MiB de Claude Code: cada revisión guarda una copia en el historial
MAX_ELEMENTS, MAX_DEPTH = 20_000, 80
MAX_DOWNLOADS, MAX_DOWNLOAD_BYTES = 8, 1_000_000
DOWNLOAD_MIMES = ("text/plain", "text/csv", "application/json", "text/markdown")
TAGS = {"div", "span", "p", "h1", "h2", "h3", "h4", "h5", "h6", "a", "img", "ul", "ol", "li", "section", "header", "footer", "nav", "main", "article",
        "aside", "strong", "em", "b", "i", "u", "small", "br", "hr", "table", "thead", "tbody", "tfoot", "tr", "td", "th", "caption", "button", "figure", "figcaption",
        "blockquote", "label", "input", "select", "option", "textarea", "canvas", "pre", "code", "details", "summary", "progress", "meter", "dl", "dt", "dd",
        "svg", "g", "rect", "circle", "ellipse", "line", "polyline", "polygon", "path", "text", "tspan", "defs", "lineargradient", "radialgradient", "stop", "title", "desc",
        "style", "script"}
_ATTR = re.compile(r"^(class|id|style|alt|title|width|height|role|lang|dir|tabindex|aria-[a-z-]+|data-[a-z0-9-]+|type|value|min|max|step|placeholder|checked|disabled|"
                   r"readonly|selected|name|for|colspan|rowspan|open|rows|cols|href|src|x|y|x1|y1|x2|y2|cx|cy|r|rx|ry|d|points|fill|stroke|stroke-width|stroke-linecap|"
                   r"stroke-linejoin|opacity|transform|viewbox|xmlns|offset|stop-color|stop-opacity|font-size|font-family|font-weight|text-anchor|dominant-baseline|dy|"
                   r"preserveaspectratio|low|high|optimum)$", re.I)
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0e-\x1f\x7f]")
_IMG = re.compile(r"^data:image/(png|jpeg|gif|webp);base64,[A-Za-z0-9+/=]+$")
_INPUT_TYPES = {"text", "number", "range", "checkbox", "radio", "button", "date", "color", "search", "email", "hidden"}
# APIs de red, navegación, almacenamiento y evaluación dinámica que un script de página NO necesita (CSP ya las bloquea; esto rechaza antes).
_SCRIPT_BAD = [
    (r"\bfetch\s*\(", "fetch"), (r"\bXMLHttpRequest\b", "XMLHttpRequest"), (r"\bWebSocket\b", "WebSocket"), (r"\bEventSource\b", "EventSource"),
    (r"\bsendBeacon\b", "sendBeacon"), (r"\bimportScripts\b", "importScripts"), (r"\bimport\s*\(", "import()"), (r"(?<![\w$.])import\s+[\w{*]", "import estático"),
    (r"\beval\s*\(", "eval"), (r"\bnew\s+Function\b|(?<![\w$.])Function\s*\(", "Function"), (r"\bsetTimeout\s*\(\s*['\"`]", "setTimeout(texto)"),
    (r"\bsetInterval\s*\(\s*['\"`]", "setInterval(texto)"), (r"(?<![\w$])(?:window\s*\.\s*|self\s*\.\s*|globalThis\s*\.\s*)?top\s*(?:\.|\[)", "top"),
    (r"\b(?:window\s*\.\s*)?parent\s*\.\s*(?!postMessage\b)\w+", "parent.*"), (r"\bwindow\s*\.\s*open\b|(?<![\w$.])open\s*\(", "window.open"),
    (r"\blocation\s*(?:\.|=|\[)", "location"), (r"\bdocument\s*\.\s*(?:cookie|domain|write|writeln)\b", "document.cookie/write"),
    (r"\b(?:localStorage|sessionStorage|indexedDB|caches)\b", "almacenamiento"), (r"\bnavigator\s*\.\s*(?:serviceWorker|sendBeacon|clipboard|geolocation)\b", "navigator.*"),
    (r"\bnew\s+(?:Shared)?Worker\b", "Worker"), (r"\.\s*(?:innerHTML|outerHTML)\s*=|insertAdjacentHTML|createContextualFragment|\bsrcdoc\b", "inyección de HTML"),
    (r"createElement\s*\(\s*['\"`](?:script|iframe|object|embed|link|base|form)", "createElement peligroso"), (r"\bsetAttribute\s*\(\s*['\"`]\s*on", "setAttribute(on*)"),
]
_SCRIPT_BAD_RE = [(re.compile(p), n) for p, n in _SCRIPT_BAD]
LIBS = {
    # bibliotecas EMPAQUETADAS por nombre (se inyectan con nonce; nada se descarga). `andromeda-page` es el puente con el anfitrión.
    "andromeda-page": ("(function(){var P=window.parent;var pend={},seq=0;var send=function(m){m.andromeda='page';P.postMessage(m,'*')};"
                       "window.Andromeda=Object.freeze({download:function(name,text){send({type:'download',name:String(name).slice(0,80),text:String(text).slice(0,1000000)})},"
                       "resize:function(h){send({type:'resize',height:Math.max(0,Math.min(20000,Number(h)||0))})},ready:function(){send({type:'ready'})},"
                       # 15-dic: LLM local (como window.claude.complete). Solo responde si la página declara `llm: true`; el panel media.
                       "complete:function(x,o){return new Promise(function(ok,ko){var id=++seq;pend[id]=[ok,ko];"
                       "var m={type:'complete',id:id,max_tokens:Number(o&&o.max_tokens)||512};if(typeof x==='string')m.prompt=x.slice(0,20000);else m.messages=x;send(m)})}});"
                       "window.addEventListener('message',function(e){if(e.source!==P)return;var d=e.data;if(!d||d.andromeda!=='page-reply'||!pend[d.id])return;"
                       "var p=pend[d.id];delete pend[d.id];if(d.error)p[1](new Error(String(d.error)));else p[0](String(d.text||''))});})();"),
}
DEFAULT_LIBS = ("andromeda-page",)


class PageError(ValueError):
    pass


def _style_problem(v: str) -> str | None:
    low = v.lower()
    for bad in ("expression(", "@import", "javascript:", "behavior:", "-moz-binding"):
        if bad in low:
            return f"estilo con «{bad}»"
    for m in re.finditer(r"url\(\s*['\"]?([^'\")]*)", low):
        if not (m.group(1).startswith("data:image/") or m.group(1).startswith("#")):
            return "estilo con url() externa"
    return None


def script_problems(code: str) -> list[str]:
    return sorted({n for rx, n in _SCRIPT_BAD_RE if rx.search(code)})


def _walk(root) -> list[str]:
    problems: list[str] = []
    count = 0
    stack = [(root, 0)]
    while stack:
        el, depth = stack.pop()
        count += 1
        if count > MAX_ELEMENTS:
            return ["demasiados elementos"]
        if depth > MAX_DEPTH:
            return ["anidamiento excesivo"]
        if not isinstance(el.tag, str):
            problems.append("comentarios o instrucciones no permitidos")
            continue
        tag = etree.QName(el).localname.lower()
        if el is not root and tag not in TAGS:
            problems.append(f"etiqueta no permitida <{tag}>")
            continue
        for k, v in el.attrib.items():
            name = (etree.QName(k).localname if k.startswith("{") else k).lower()
            v = str(v)
            if k.startswith("{"):
                problems.append(f"atributo con espacio de nombres «{name}»")
            elif name.startswith("on"):
                problems.append(f"manejador «{name}» (usa addEventListener en un <script>)")
            elif not _ATTR.match(name):
                problems.append(f"atributo no permitido «{name}»")
            elif name == "style" and (p := _style_problem(v)):
                problems.append(p)
            elif name == "href" and not v.startswith("#"):
                problems.append("enlace no interno (solo #ancla)")
            elif name == "src" and not _IMG.match(v):
                problems.append("recurso externo (solo imágenes data: incrustadas)")
            elif name == "type" and tag == "input" and v.lower() not in _INPUT_TYPES:
                problems.append(f"input type «{v[:20]}» no permitido")
            elif name == "type" and tag == "script" and v.lower() not in ("application/json", "application/ld+json"):
                problems.append("<script type> distinto de JSON de datos (no se admiten módulos ni tipos raros)")
        if tag == "script":
            if "src" in {a.lower() for a in el.attrib}:
                problems.append("<script src> remoto no permitido (usa «libs» empaquetadas)")
            elif (el.get("type") or "").lower() not in ("application/json", "application/ld+json"):
                problems += [f"script: {p}" for p in script_problems((el.text or "") + "".join(etree.tostring(c, encoding="unicode") for c in el))]
        elif tag == "style":
            if (p := _style_problem(el.text or "")):
                problems.append(p)
        elif tag == "svg" and el.get("xmlns") and el.get("xmlns") not in ("http://www.w3.org/2000/svg",):
            problems.append("xmlns no permitido")
        for c in el:
            stack.append((c, depth + 1))
    return problems


def parse(source: str):
    if not isinstance(source, str):
        raise PageError("«html» debe ser texto")
    if len(source.encode("utf-8")) > MAX_HTML:
        raise PageError(f"la página pesa más de {MAX_HTML // 1000} KB")
    if _CONTROL.search(source):                             # HTML no los admite
        raise PageError("la página contiene caracteres de control")
    try:
        return lh.fromstring('<div id="__r">' + source + "</div>")
    except (etree.ParserError, etree.XMLSyntaxError, ValueError) as exc:
        raise PageError(f"marcado mal formado: {str(exc)[:80]}") from exc


def validate_html(source: str) -> list[str]:
    """Problemas (lista vacía = válida). Falla cerrado: un error de análisis también es un problema."""
    try:
        # `<svg/a=b>` es `<svg a=b>` para el navegador; la libxml2 del lxml de Windows no ve ese atributo
        root = parse(re.sub(r"(<[a-zA-Z][\w:-]*)/(?=[^>\s])", r"\1 ", source) if isinstance(source, str) else source)
    except PageError as exc:
        return [str(exc)]
    return sorted(set(_walk(root)))[:8]


def validate_content(content) -> dict:
    if not isinstance(content, dict) or not isinstance(content.get("html"), str):
        raise PageError("una página es {html, libs?, downloads?, llm?}")
    extra = set(content) - {"html", "libs", "downloads", "title", "llm"}
    if extra:
        raise PageError(f"campos no admitidos: {', '.join(sorted(map(str, extra)))[:80]}")
    libs = content.get("libs", list(DEFAULT_LIBS))
    if not isinstance(libs, list) or len(libs) > 8 or any(not isinstance(l, str) or l not in LIBS for l in libs):
        raise PageError(f"«libs» solo admite bibliotecas empaquetadas: {', '.join(LIBS)}")
    dl = content.get("downloads", [])
    if not isinstance(dl, list) or len(dl) > MAX_DOWNLOADS:
        raise PageError(f"«downloads»: lista de como mucho {MAX_DOWNLOADS}")
    names = set()
    for d in dl:
        if (not isinstance(d, dict) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,60}\.(txt|csv|json|md)", str(d.get("name", ""))) or d.get("mime") not in DOWNLOAD_MIMES
                or d["name"] in names):
            raise PageError("cada descarga declarada: {name: nombre.txt|csv|json|md único, mime: " + "|".join(DOWNLOAD_MIMES) + "}")
        names.add(d["name"])
    if "llm" in content and not isinstance(content["llm"], bool):
        raise PageError("«llm» es true o false (la página usa el LLM local con Andromeda.complete)")
    probs = validate_html(content["html"])
    if probs:
        raise PageError("página no permitida: " + "; ".join(probs))
    return content


# ── barra de diseño: elegir un elemento en la vista y cambiar su texto o su aspecto ──
_ESTILO = {"color": r"#[0-9a-f]{6}|var\(--[a-z0-9-]{1,40}\)", "background-color": r"#[0-9a-f]{6}|transparent|var\(--[a-z0-9-]{1,40}\)", "font-size": r"\d{1,3}(?:\.\d{1,2})?px",
           "font-weight": r"[1-9]00", "text-align": r"left|center|right", "font-family": r"[A-Za-z][A-Za-z ,-]{0,79}|var\(--[a-z0-9-]{1,40}\)", "padding": r"\d{1,3}(?:\.\d{1,2})?px"}
MAX_EDITS = 400
_NO_EDITABLE = ("script", "style", "option")
# Va el primero y en la fase de captura: mientras se edita, los clics eligen elementos y no llegan a la página.
_PICKER = ("(function(){var P=window.parent,sel=[],PR=" + str(sorted(_ESTILO)).replace(" ", "") + ";"
           "function up(t){while(t&&t.nodeType===1&&!t.hasAttribute('data-ax-n'))t=t.parentElement;return t&&t.nodeType===1?t:null}"
           "function by(n){return document.querySelector('[data-ax-n=\"'+n+'\"]')}"
           "function mark(){document.querySelectorAll('[data-ax-sel]').forEach(function(e){e.removeAttribute('data-ax-sel')});sel.forEach(function(n){var e=by(n);if(e)e.setAttribute('data-ax-sel','')})}"
           "function info(e){var c=getComputedStyle(e),s={};PR.forEach(function(k){s[k]=c.getPropertyValue(k)});"
           "return{n:Number(e.getAttribute('data-ax-n')),tag:e.tagName.toLowerCase(),cls:String(e.getAttribute('class')||'').slice(0,80),leaf:!e.children.length,text:(e.textContent||'').slice(0,2000),style:s}}"
           "['mousedown','mouseup','click','dblclick','pointerdown','pointerup','touchstart','touchend','submit','change','input','keydown'].forEach(function(k){window.addEventListener(k,function(ev){"
           "ev.stopImmediatePropagation();if(k!=='touchstart')ev.preventDefault();if(k!=='click')return;var e=up(ev.target);if(e)P.postMessage({andromeda:'page-design',type:'pick',add:!!(ev.shiftKey||ev.metaKey||ev.ctrlKey),el:info(e)},'*')},true)});"
           "window.addEventListener('message',function(ev){if(ev.source!==P)return;var d=ev.data;if(!d||d.andromeda!=='page-design')return;"
           "if(d.type==='sel'){sel=(d.ns||[]).map(Number);mark()}"
           "if(d.type==='same'){var b=by(Number(d.n));if(!b)return;var c=b.getAttribute('class')||'',o=[];document.querySelectorAll(b.tagName+'[data-ax-n]').forEach(function(e){if((e.getAttribute('class')||'')===c)o.push(info(e))});P.postMessage({andromeda:'page-design',type:'same',els:o.slice(0,200)},'*')}"
           "if(d.type==='paint')(d.edits||[]).forEach(function(x){var e=by(Number(x.n));if(!e)return;if(typeof x.text==='string'&&!e.children.length)e.textContent=x.text;"
           "PR.forEach(function(k){if(x.style&&x.style[k])e.style.setProperty(k,x.style[k])})})});"
           "P.postMessage({andromeda:'page-design',type:'ready'},'*')})();")


def _editables(root) -> list:
    return [e for e in root.iter() if e is not root and isinstance(e.tag, str) and e.tag.lower() not in _NO_EDITABLE]


def _dentro(root) -> str:
    return (root.text or "") + "".join(lh.tostring(c, encoding="unicode") for c in root)


def edit(source: str, edits) -> str:
    """Aplica los cambios de la barra de diseño. `n` es el número de elemento que puso `build_document(edit=True)` en esa misma revisión."""
    if not isinstance(edits, list) or not edits or len(edits) > MAX_EDITS or not all(isinstance(x, dict) for x in edits):
        raise PageError(f"«edits» es una lista de 1 a {MAX_EDITS} cambios")
    root = parse(source)
    els = _editables(root)
    for x in edits:
        n = x.get("n")
        if not isinstance(n, int) or isinstance(n, bool) or not 0 <= n < len(els):
            raise PageError("ese elemento ya no está en la página")
        el = els[n]
        if "text" in x:
            if len(el) or not isinstance(x["text"], str):
                raise PageError("solo se escribe en elementos que son nada más que texto")
            el.text = x["text"][:5000]
        estilo = x.get("style") or {}
        if not isinstance(estilo, dict) or any(k not in _ESTILO or not re.fullmatch(_ESTILO[k], str(v), re.I) for k, v in estilo.items()):
            raise PageError("ese cambio de estilo no se admite")
        if estilo:
            cur = {k.strip().lower(): v.strip() for k, _, v in (p.partition(":") for p in (el.get("style") or "").split(";")) if v}
            el.set("style", "; ".join(f"{k}: {v}" for k, v in {**cur, **estilo}.items()))
    return _dentro(root)


def build_document(content: dict, nonce: str | None, *, inert: bool = False, edit: bool = False) -> str:
    """Documento completo a partir del árbol VALIDADO. `nonce` se pone en cada <script> (los inyectados después no lo tienen → bloqueados).
    `inert=True` (exportación): los scripts pasan a type=text/plain. `edit=True` (barra de diseño): cada elemento lleva su número y un clic lo elige."""
    validate_content(content)
    root = parse(content["html"])
    for n, el in enumerate(_editables(root) if edit and nonce else []):
        el.set("data-ax-n", str(n))
    for el in root.iter("script"):
        if (el.get("type") or "").lower() in ("application/json", "application/ld+json"):
            continue
        if inert:
            el.set("type", "text/plain")
        elif nonce:
            el.set("nonce", nonce)
    body = _dentro(root)
    libs = "".join(f'<script nonce="{escape(nonce, quote=True)}">{LIBS[l]}</script>' for l in content.get("libs", list(DEFAULT_LIBS))) if nonce and not inert else ""
    decl = escape(",".join(d["name"] for d in content.get("downloads", [])), quote=True)
    if edit and nonce:
        libs = (f'<style>[data-ax-n]{{cursor:pointer}}[data-ax-n]:hover{{outline:1px dashed #3b5bdb}}[data-ax-sel]{{outline:2px solid #3b5bdb!important;outline-offset:1px}}</style>'
                f'<script nonce="{escape(nonce, quote=True)}">{_PICKER}</script>') + libs
    meta = "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; img-src data:; style-src 'unsafe-inline'\">" if inert else ""
    return (f"<!doctype html><html><head><meta charset=\"utf-8\">{meta}<style>html,body{{margin:0;font-family:system-ui,sans-serif}}</style></head>"
            f"<body data-downloads=\"{decl}\" data-llm=\"{'1' if content.get('llm') else '0'}\">{libs}{body}</body></html>")
