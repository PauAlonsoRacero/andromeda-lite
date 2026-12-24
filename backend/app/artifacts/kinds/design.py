"""design.py — ART-04: artboards HTML/SVG. El contenido es NO FIABLE: se RECHAZA (no se «limpia» a medias) todo lo que ejecute o conecte:
scripts, iframes, formularios, manejadores on*, enlaces o imágenes externas, url() que no sea una imagen incrustada, @import.
El visor lo muestra en un iframe sandbox sin acceso a la API; la selección sale por postMessage con esquema validado (frontend)."""
from __future__ import annotations

import io
import re
from functools import cached_property
from html import escape
from pathlib import Path

from lxml import etree
from lxml import html as lh

from app.artifacts.kinds import ExportError, Kind, register, safe_name
from app.artifacts.kinds import design_layers as dl
from app.environments import design_system, design_templates

MAX_ARTBOARDS, MAX_SOURCE = 20, 300_000
HTML_TAGS = {"div", "span", "p", "h1", "h2", "h3", "h4", "h5", "h6", "a", "img", "ul", "ol", "li", "section", "header", "footer", "nav", "main", "article",
             "aside", "strong", "em", "b", "i", "u", "small", "br", "hr", "table", "thead", "tbody", "tr", "td", "th", "button", "figure", "figcaption", "blockquote", "label"}
SVG_TAGS = {"svg", "g", "rect", "circle", "ellipse", "line", "polyline", "polygon", "path", "text", "tspan", "defs", "lineargradient", "radialgradient",
            "stop", "clippath", "title", "desc", "image"}
_OK_ATTR = re.compile(r"^(class|id|style|alt|title|width|height|role|lang|dir|tabindex|aria-[a-z-]+|data-[a-z0-9-]+|x|y|x1|y1|x2|y2|cx|cy|r|rx|ry|d|points|"
                      r"fill|stroke|stroke-width|stroke-linecap|stroke-linejoin|opacity|fill-opacity|transform|viewbox|xmlns|offset|stop-color|stop-opacity|"
                      r"font-size|font-family|font-weight|text-anchor|dominant-baseline|dy|gradientunits|gradienttransform|preserveaspectratio|href|src|type|colspan|rowspan)$", re.I)
_IMG = re.compile(r"^data:image/(png|jpeg|gif|webp);base64,[A-Za-z0-9+/=]+$")
_TOKEN_K, _TOKEN_V = re.compile(r"^--[a-z0-9-]{1,40}$"), re.compile(r"^[#a-zA-Z0-9 ,.()%/\"'_-]{1,80}$")


def _style_problem(v: str) -> str | None:
    low = v.lower()
    for bad in ("expression(", "@import", "javascript:", "behavior:", "-moz-binding"):
        if bad in low:
            return f"estilo con «{bad}»"
    for m in re.finditer(r"url\(\s*['\"]?([^'\")]*)", low):
        if not (m.group(1).startswith("data:image/") or m.group(1).startswith("#")):
            return "estilo con url() externa"
    return None


def _walk(root, kind: str) -> list[str]:
    problems = []
    tags = HTML_TAGS if kind == "html" else SVG_TAGS
    for el in root.iter():
        if not isinstance(el.tag, str):
            problems.append("comentarios o instrucciones no permitidos")
            continue
        tag = etree.QName(el).localname.lower()
        if el is not root and tag not in tags:
            problems.append(f"etiqueta no permitida <{tag}>")
        for k, v in el.attrib.items():
            name = etree.QName(k).localname.lower() if k.startswith("{") else k.lower()
            if name.startswith("on"):
                problems.append(f"manejador «{name}»")
            elif not _OK_ATTR.match(name):
                problems.append(f"atributo no permitido «{name}»")
            elif name == "style" and (p := _style_problem(v)):
                problems.append(p)
            elif name == "href" and not str(v).startswith("#") and not (tag == "image" and _IMG.match(str(v))):
                problems.append("enlace externo")
            elif name == "src" and not _IMG.match(str(v)):
                problems.append("imagen externa (solo imágenes incrustadas data:)")
            elif k.startswith("{") and "xlink" in k and not str(v).startswith("#") and not (tag == "image" and _IMG.match(str(v))):
                problems.append("referencia xlink externa")
    return problems


def _parse(source: str, kind: str):
    if kind == "html":
        return lh.fromstring('<div id="__r">' + source + "</div>")
    return etree.fromstring(source.encode("utf-8"), etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=False))


def check_markup(source: str, kind: str) -> list[str]:
    if len(source) > MAX_SOURCE:
        return ["el artboard pesa demasiado"]
    try:
        root = _parse(source, kind)
    except (etree.XMLSyntaxError, etree.ParserError, ValueError) as exc:
        return [f"marcado mal formado: {str(exc)[:80]}"]
    if kind == "svg" and etree.QName(root).localname.lower() != "svg":
        return ["un artboard SVG debe empezar por <svg>"]
    return sorted(set(_walk(root, kind)))[:5]


def _inner(root) -> str:
    return (root.text or "") + "".join(lh.tostring(c, encoding="unicode") for c in root)


def edit_element(source: str, kind: str, path: list[int], changes: dict) -> str:
    """Cambia un elemento elegido por su camino de índices (el que manda el visor): texto, estilo o atributos. Devuelve el marcado nuevo."""
    root = _parse(source, kind)
    el = root
    for i in path:
        kids = [c for c in el if isinstance(c.tag, str)]
        if not isinstance(i, int) or not 0 <= i < len(kids):
            raise ValueError("elemento no encontrado en esa ruta")
        el = kids[i]
    if "text" in changes:
        for c in list(el):
            if etree.QName(c).localname.lower() not in ("tspan",) or kind == "html":
                pass
        if len(el) and kind == "html":
            raise ValueError("este elemento tiene hijos: edita uno de ellos")
        el.text = str(changes["text"])[:2000]
    if "style" in changes:
        cur = dict(p.split(":", 1) for p in (el.get("style") or "").split(";") if ":" in p)
        cur = {k.strip(): v.strip() for k, v in cur.items()}
        for k, v in (changes["style"] or {}).items():
            if not re.fullmatch(r"[a-z-]{1,40}", str(k)):
                raise ValueError("propiedad de estilo no válida")
            cur[str(k)] = str(v)
        el.set("style", "; ".join(f"{k}: {v}" for k, v in cur.items()))
    for k, v in (changes.get("attrs") or {}).items():
        el.set(str(k), str(v))
    return _inner(root) if kind == "html" else etree.tostring(root, encoding="unicode")


def tokens_css(tokens: dict) -> str:
    return ":root{" + ";".join(f"{k}:{v}" for k, v in tokens.items()) + "}"


def to_html(content: dict) -> str:
    boards = "".join(f'<section class="artboard" data-id="{escape(b["id"], quote=True)}" style="width:{int(b["width"])}px;height:{int(b["height"])}px;position:relative;overflow:hidden">'
                     f"{b['source']}</section>" for b in content["artboards"])
    return ("<!doctype html><html><head><meta charset=\"utf-8\"><meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; img-src data:; style-src 'unsafe-inline'\">"
            f"<style>{tokens_css(content.get('tokens', {}))}.artboard{{margin:16px;border:1px solid #ccc;background:#fff}}</style></head><body>{boards}</body></html>")


_FRAME_JS = ("(function(){var root=document.getElementById('ab');function path(el){var p=[];while(el&&el!==root){var i=0,s=el;while((s=s.previousElementSibling))i++;p.unshift(i);el=el.parentElement}return p}"
             "document.addEventListener('click',function(e){e.preventDefault();var t=e.target;if(!root||!root.contains(t)||t===root)return;var prev=document.querySelector('[data-sel]');if(prev)prev.removeAttribute('data-sel');"
             "t.setAttribute('data-sel','1');parent.postMessage({andromeda:'design',type:'select',path:path(t),tag:t.tagName,text:(t.textContent||'').slice(0,200)},'*')},true);"
             "document.documentElement.setAttribute('data-ready','1');parent.postMessage({andromeda:'design',type:'ready'},'*')})();")
_TOKEN_NAME = re.compile(r"^--[a-z0-9-]{1,40}$", re.I)


def frame_csp(nonce: str) -> str:
    """CSP del visor (cabecera HTTP, no meta): sandbox sin same-origin, sin red; solo corre el script del visor (con nonce)."""
    return (f"sandbox allow-scripts; default-src 'none'; style-src 'unsafe-inline'; img-src data:; script-src 'nonce-{nonce}'; "
            "base-uri 'none'; form-action 'none'; frame-ancestors 'self'")


def frame_html(content: dict, board_id: str, nonce: str) -> str:
    """Página del visor de UN artboard con el script de selección. El marcado ya pasó `check_markup` (sin scripts ni red)."""
    b = next((x for x in content["artboards"] if x["id"] == board_id), None)
    if b is None:
        raise ValueError("artboard desconocido")
    vars_ = ";".join(f"{k}:{re.sub(r'[;{}<>]', '', str(v))}" for k, v in (content.get("tokens") or {}).items() if _TOKEN_NAME.match(k))
    return ("<!doctype html><html><head><meta charset=\"utf-8\">"
            f"<style>:root{{{vars_}}}html,body{{margin:0}}[data-sel]{{outline:2px solid #3b5bdb;outline-offset:1px}}</style></head>"
            f"<body><div id=\"ab\" style=\"width:{int(b['width'])}px;height:{int(b['height'])}px;position:relative;overflow:hidden\">{b['source']}</div>"
            f"<script nonce=\"{nonce}\">{_FRAME_JS}</script></body></html>")


class Design(Kind):
    name, label, formats = "design", "Diseño", ("png", "png@2x", "png@3x", "svg", "pdf", "pdf-print", "html", "json", "zip")
    format_notes = {"png": "solo artboards con capas, el primero", "pdf": "solo artboards con capas; los de HTML/SVG van en zip o html",
                    "png@2x": "el doble de píxeles, dibujado de nuevo", "png@3x": "el triple de píxeles, dibujado de nuevo", "pdf-print": "para imprenta: 3 mm de sangre y marcas de corte"}
    @cached_property
    def templates(self) -> dict:
        st = design_system.resolve()                    # los temas se leen al usarlos: sin ellos el resto de la app arranca igual
        tokens = {k: v for k, v in design_system.css_tokens(st).items() if v.startswith("#")}
        return {
            # Lienzo tipo Canva: artboards con capas (formas, texto, imágenes); el SVG lo genera el servidor (design_layers).
            "post": {"tokens": {}, "artboards": [dl.board_from_size("post", "Tu publicación")]},
            "historia": {"tokens": {}, "artboards": [dl.board_from_size("historia", "Tu historia")]},
            "a4": {"tokens": {}, "artboards": [dl.board_from_size("a4", "Tu cartel")]},
            "presentacion": {"tokens": {}, "artboards": [dl.board_from_size("presentacion", "Tu diapositiva")]},
            **{p: {"tokens": tokens, "artboards": [design_templates.template(p, st)]} for p in ("ig_post", "ig_story", "linkedin_card", "youtube_thumb", "poster_a4")},
            "tarjeta": {"tokens": {"--primary": "#3b5bdb", "--surface": "#ffffff"}, "artboards": [{"id": "a1", "name": "Tarjeta", "kind": "html", "width": 480, "height": 240,
                        "source": '<div style="padding:24px;font-family:sans-serif;background:var(--surface)"><h2 style="color:var(--primary)">Título</h2><p>Texto de la tarjeta.</p></div>'}]},
            "logo": {"tokens": {"--primary": "#3b5bdb"}, "artboards": [{"id": "a1", "name": "Logo", "kind": "svg", "width": 200, "height": 200,
                     "source": '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 200"><circle cx="100" cy="100" r="80" fill="#3b5bdb"/><text x="100" y="112" font-size="40" text-anchor="middle" fill="#ffffff">A</text></svg>'}]},
            "empty": {"tokens": {}, "artboards": []},
        }

    def prepare(self, content):
        """Un artboard con capas creado sin `source` (o con uno viejo) salía vacío en SVG/HTML: el marcado se genera siempre aquí."""
        if not isinstance(content, dict) or not isinstance(content.get("artboards"), list):
            return content
        boards = []
        for b in content["artboards"]:
            if isinstance(b, dict) and isinstance(b.get("layers"), list) and b.get("kind", "svg") == "svg" and not dl.check_layers(b["layers"]) \
                    and all(isinstance(b.get(k), int) for k in ("width", "height")) and dl._color_ok(b.get("background", "none")):
                b = {**b, "kind": "svg", "source": dl.svg_from_board(b)}
            boards.append(b)
        return {**content, "artboards": boards}

    def validate(self, content) -> dict:
        if not isinstance(content, dict) or not isinstance(content.get("artboards"), list):
            raise ValueError("un diseño necesita «artboards» (lista)")
        if len(content["artboards"]) > MAX_ARTBOARDS:
            raise ValueError(f"máximo {MAX_ARTBOARDS} artboards")
        toks = content.get("tokens", {})
        if not isinstance(toks, dict) or len(toks) > 60 or any(not _TOKEN_K.match(str(k)) or not _TOKEN_V.match(str(v)) for k, v in toks.items()):
            raise ValueError("«tokens» no válidos (nombres --así y valores simples)")
        seen = set()
        for b in content["artboards"]:
            if not isinstance(b, dict) or not re.fullmatch(r"[A-Za-z0-9_-]{1,20}", str(b.get("id", ""))) or b["id"] in seen:
                raise ValueError("cada artboard necesita un «id» único (letras, números, - o _)")
            seen.add(b["id"])
            if b.get("kind") not in ("html", "svg") or not isinstance(b.get("source"), str):
                raise ValueError(f"artboard {b['id']}: «kind» html|svg y «source» texto")
            for dim in ("width", "height"):
                if not isinstance(b.get(dim), int) or not 16 <= b[dim] <= 4000:
                    raise ValueError(f"artboard {b['id']}: «{dim}» entre 16 y 4000")
            if "layers" in b:
                if b["kind"] != "svg":
                    raise ValueError(f"artboard {b['id']}: las capas solo van en artboards SVG")
                errs = dl.check_layers(b["layers"])
                if errs:
                    raise ValueError(f"artboard {b['id']}: " + "; ".join(errs))
                if "background" in b and not dl._color_ok(b["background"]):
                    raise ValueError(f"artboard {b['id']}: «background» debe ser #rrggbb o none")
            probs = check_markup(b["source"], b["kind"])
            if probs:
                raise ValueError(f"artboard {b['id']} no permitido: " + "; ".join(probs))
        return content

    def expand_ops(self, content, ops):
        """`edit_element {artboard, path:[i,j], changes:{text,style,attrs}}` → un `set` del marcado de ese artboard."""
        out = []
        cur = {b["id"]: (i, dict(b)) for i, b in enumerate(content["artboards"])}
        for o in ops:
            if isinstance(o, dict) and o.get("op") == "edit_element":
                if o.get("artboard") not in cur:
                    raise ValueError("edit_element: artboard desconocido")
                i, b = cur[o["artboard"]]
                new = edit_element(b["source"], b["kind"], list(o.get("path") or []), o.get("changes") or {})
                b["source"] = new
                cur[o["artboard"]] = (i, b)
                out.append({"op": "set", "path": f"/artboards/{i}/source", "value": new})
            else:
                out.append(o)
        return self._regenerar(content, out)

    def _regenerar(self, content, ops):
        """Si un parche toca las capas, el fondo o el tamaño de un artboard con capas, el SVG se vuelve a GENERAR en el servidor
        (se añade un `set` de /artboards/i/source al final): el cliente nunca escribe el SVG de un lienzo."""
        import copy
        tocados: dict[int, dict] = {}
        pat = re.compile(r"^/artboards/(\d+)(?:/(layers|background|width|height))?(?:/.*)?$")
        for o in ops:
            m = pat.match(str(o.get("path", ""))) if isinstance(o, dict) else None
            if not m or o.get("op") not in ("set", "add", "remove"):
                continue
            i = int(m.group(1))
            if m.group(2) is None:
                if o.get("op") in ("set", "add") and isinstance(o.get("value"), dict) and "layers" in o["value"]:
                    tocados[i] = None                                              # artboard nuevo entero: se resuelve abajo
                continue
            if i < len(content["artboards"]) and (m.group(2) == "layers" or "layers" in content["artboards"][i]):
                tocados[i] = None
        if not tocados:
            return ops
        from app.artifacts.patch import apply_ops
        try:
            nuevo = apply_ops(copy.deepcopy(content), ops)
        except Exception:                                                          # noqa: BLE001 — el error real lo da el parche
            return ops
        extra = []
        for i in sorted(tocados):
            if i < len(nuevo.get("artboards", [])) and isinstance(nuevo["artboards"][i], dict) and "layers" in nuevo["artboards"][i]:
                b = nuevo["artboards"][i]
                if dl.check_layers(b.get("layers")):
                    continue                                                       # la validación posterior dará el error exacto
                extra.append({"op": "set", "path": f"/artboards/{i}/source", "value": dl.svg_from_board(b)})
        return ops + extra

    def export(self, art: dict, fmt: str, directory: Path):
        self._check_fmt(fmt)
        from app.artifacts import export_fidelity, export_map
        c = art["content"]
        escala, sangre = int(fmt[4]) if fmt.startswith("png@") else 1, fmt == "pdf-print"
        fmt = fmt.split("@")[0].split("-")[0]
        name = safe_name(art["title"] + (f"-{escala}x" if escala > 1 else "-imprenta" if sangre else ""), fmt)
        _, declared = export_map.expected("design", c, fmt)
        if fmt == "json":
            import json
            return json.dumps(c, ensure_ascii=False, indent=1).encode("utf-8"), "application/json", name
        if not c["artboards"]:
            raise ExportError("el diseño está vacío: añade un lienzo antes de exportar")
        if fmt == "html":
            data = to_html(c).encode("utf-8")
            lh.fromstring(data)
            from app.artifacts import artifact_package
            artifact_package.assert_self_contained(data)
            export_fidelity.finish("design", c, "html", data, declared=declared)
            return data, "text/html; charset=utf-8", name
        if fmt == "zip":
            return self._zip(art, c, name)
        if fmt in ("png", "pdf"):
            capas = [b for b in c["artboards"] if "layers" in b]
            if not capas:
                raise ExportError("PNG y PDF solo para artboards con capas; los de HTML/SVG van en el zip (formato «zip») o como HTML")
            if fmt == "png":
                if capas[0]["width"] * capas[0]["height"] * escala ** 2 > dl.MAX_PNG_PIXELS:
                    raise ExportError(f"a {escala}x el PNG pasa de {dl.MAX_PNG_PIXELS // 1_000_000} millones de píxeles: usa una escala menor o el PDF")
                data = dl.render_png(capas[0], escala)
                from PIL import Image
                im = Image.open(io.BytesIO(data))
                if im.size != (int(capas[0]["width"]) * escala, int(capas[0]["height"]) * escala):
                    raise ExportError("el PNG generado no tiene el tamaño del artboard")
                if len(c["artboards"]) > 1 and not any("solo se export" in d for d in declared):
                    declared.append(f"solo se exportó el artboard «{capas[0]['id']}»; hay {len(c['artboards']) - 1} más (usa el zip para todos)")
                export_fidelity.finish("design", c, "png", data, declared=declared, check_text=False)
                return data, "image/png", name
            data = dl.render_pdf(capas, bleed_mm=3 if sangre else 0)
            from pypdf import PdfReader
            if len(PdfReader(io.BytesIO(data)).pages) != len(capas):
                raise ExportError("el PDF generado no tiene una página por artboard")
            from app.docspec.pipeline.render import aviso_glifos
            textos = [str(ly.get("text", "")) for b in capas for ly in b["layers"] if ly.get("type") == "text"]
            export_fidelity.finish("design", c, "pdf", data, declared=declared, warnings=aviso_glifos(textos), check_text=False)
            return data, "application/pdf", name
        svgs = [b for b in c["artboards"] if b["kind"] == "svg"]
        if not svgs:
            raise ExportError("no hay artboards SVG que exportar")
        data = svgs[0]["source"].encode("utf-8")
        etree.fromstring(data, etree.XMLParser(resolve_entities=False, no_network=True))
        extra = [f"artboards HTML sin exportar a SVG: {', '.join(b['id'] for b in c['artboards'] if b['kind'] == 'html')}"] if any(b["kind"] == "html" for b in c["artboards"]) else []
        if len(c["artboards"]) > 1:
            extra.append(f"solo se exportó el artboard «{svgs[0]['id']}»; hay {len(c['artboards']) - 1} más (usa el zip para todos)")
        export_fidelity.finish("design", c, "svg", data, declared=list(dict.fromkeys(declared + extra)), check_text=False)
        return data, "image/svg+xml", name

    def _zip(self, art: dict, c: dict, name: str):
        """ART2-032: TODOS los artboards. Con capas → PNG + SVG; SVG → SVG; HTML → .html autocontenido (sin renderizador seguro no se rasteriza: se avisa)."""
        import hashlib
        import json
        import zipfile
        from app.artifacts import export_fidelity
        files: dict[str, bytes] = {}
        declared: list[str] = []
        used: set[str] = set()
        for b in c["artboards"]:
            stem = re.sub(r"[^A-Za-z0-9_-]+", "-", str(b["id"])) or "artboard"
            while stem in used:
                stem += "_"
            used.add(stem)
            if "layers" in b:
                png = dl.render_png(b)
                from PIL import Image
                if Image.open(io.BytesIO(png)).size != (int(b["width"]), int(b["height"])):
                    raise ExportError(f"el PNG de «{b['id']}» no tiene el tamaño del artboard")
                files[f"{stem}.png"] = png
                files[f"{stem}.svg"] = b["source"].encode("utf-8")
            elif b["kind"] == "svg":
                files[f"{stem}.svg"] = b["source"].encode("utf-8")
                declared.append(f"«{b['id']}»: SVG sin capas, sin PNG (no hay rasterizador seguro de SVG de texto libre)")
            else:
                files[f"{stem}.html"] = to_html({"tokens": c.get("tokens", {}), "artboards": [b]}).encode("utf-8")
                declared.append(f"«{b['id']}»: artboard HTML exportado como .html autocontenido, SIN PNG/PDF (no hay renderizador seguro)")
        for fn, data in files.items():
            if fn.endswith(".svg"):
                etree.fromstring(data, etree.XMLParser(resolve_entities=False, no_network=True))
        capas = [b for b in c["artboards"] if "layers" in b]
        if capas:
            files["todos.pdf"] = dl.render_pdf(capas)
            if len(c["artboards"]) > len(capas):
                declared.append("todos.pdf lleva solo los artboards con capas")
        man = {"format": 1, "artboards": len(c["artboards"]), "declared": declared,
               "files": {k: hashlib.sha256(v).hexdigest() for k, v in sorted(files.items())}}
        files["manifest.json"] = json.dumps(man, ensure_ascii=False, indent=1).encode("utf-8")
        if declared:
            files["LEEME-exportacion.txt"] = ("Lo que NO se pudo representar en esta exportación:\n- " + "\n- ".join(declared) + "\n").encode("utf-8")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for k, v in files.items():
                z.writestr(k, v)
        data = buf.getvalue()
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if z.testzip() is not None or len([n for n in z.namelist() if n.endswith((".png", ".svg", ".html")) and n != "todos.pdf"]) < len(c["artboards"]):
                raise ExportError("el zip generado no contiene todos los artboards")
        export_fidelity.finish("design", c, "zip", data, declared=declared, check_text=False)
        return data, "application/zip", name


register(Design())
