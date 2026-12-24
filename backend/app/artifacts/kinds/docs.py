"""docs.py — ART-02: documento = DocSpec (core/docgen). Markdown de ida y vuelta, HTML escapado, DOCX y PDF verificados."""
from __future__ import annotations

import io
import re
import tempfile
from html import escape
from pathlib import Path

from app.artifacts import export_fidelity
from app.artifacts.kinds import ExportError, Kind, register, safe_name
from app.docspec.pipeline import from_markdown, render, schemas
from app.docspec.pipeline.render import item_text
from app.environments import design_system as _ds
from app.environments import docs_engine, layers, scene

MAX_DOC_BYTES = 2 * 1024 * 1024
BLOCK_ID = re.compile(r"^b[a-z0-9]{5,15}$")
BLOCK_OPS = ("block_set", "block_insert", "block_delete", "block_move", "blocks_ensure_ids")


def _id_path(path) -> bool:
    """¿Es una ruta «/blocks/<id>/…» (segundo tramo ni índice ni «-»)?"""
    if not isinstance(path, str) or not path.startswith("/blocks/"):
        return False
    seg = path[8:].split("/", 1)[0]
    return bool(seg) and not seg.isdigit() and seg != "-"


class BlockGone(ValueError):
    """La operación apunta a un bloque que ya no existe (borrado por otra edición)."""


def new_block_id(used) -> str:
    """Id estable de bloque («b» + 8 hex), distinto de los ya usados."""
    import uuid
    while True:
        i = "b" + uuid.uuid4().hex[:8]
        if i not in used:
            return i


def block_sig(b: dict) -> str:
    """Firma del contenido de un bloque SIN su id (para alinear y detectar cambios)."""
    import json
    return json.dumps({k: v for k, v in b.items() if k != "id"}, ensure_ascii=False, sort_keys=True)


def has_ids(blocks) -> bool:
    return any(isinstance(b, dict) and b.get("id") for b in blocks or [])


def ensure_ids(blocks: list) -> list:
    """Copia de `blocks` con id en todos y sin repetidos (el primero que lo tenía lo conserva). No toca el resto."""
    used: set[str] = set()
    out = []
    for b in blocks:
        b = dict(b)
        i = b.get("id")
        if not isinstance(i, str) or not BLOCK_ID.match(i) or i in used:
            i = new_block_id(used)
        used.add(i)
        b["id"] = i
        out.append(b)
    return out


def reassign_ids(old: list, new: list) -> list:
    """Sustitución de `/blocks` entera (editor antiguo, Markdown): conserva el id de los bloques que siguen siendo «el mismo»
    (mismo contenido, o mismo tipo en la misma posición dentro de un tramo cambiado) y da id nuevo al resto."""
    import difflib
    given = [b.get("id") if isinstance(b, dict) and isinstance(b.get("id"), str) and BLOCK_ID.match(b["id"]) else None for b in new]
    old_ids = {b.get("id") for b in old if b.get("id")}
    out = [dict(b) for b in new]
    for b in out:
        b.pop("id", None)
    # un id que el cliente ya trae solo se respeta si es de un bloque existente (o inédito) y no se repite
    seen: set[str] = set()
    keep: dict[int, str] = {}
    for k, i in enumerate(given):
        if i and i not in seen:
            seen.add(i)
            keep[k] = i
    sm = difflib.SequenceMatcher(a=[block_sig(b) for b in old], b=[block_sig(b) for b in out], autojunk=False)
    for tag, a1, a2, b1, b2 in sm.get_opcodes():
        for k in range(b1, b2):
            if k in keep:
                continue
            j = a1 + (k - b1)
            if tag == "equal" or (tag == "replace" and j < a2 and old[j].get("type") == out[k].get("type")):
                oi = old[j].get("id")
                if oi and oi not in seen:
                    seen.add(oi)
                    keep[k] = oi
    for k, b in enumerate(out):
        i = keep.get(k) or new_block_id(seen | old_ids)
        seen.add(i)
        b["id"] = i
    return out
_LINK = re.compile(r"\[([^\]]{1,500}+)\]\(([^)\s]{1,2000}+)\)")      # SA5-03: posesivo y con tope (sin retroceso)


def safe_url(u: str) -> str | None:
    u = (u or "").strip()
    return u if re.match(r"^(https?://|mailto:)", u, re.I) else None


def _inline_html(text: str) -> str:
    """**negrita**, *cursiva*, `código` y [enlaces](http…) — todo lo demás se escapa; un enlace con otro esquema (javascript:) queda como texto."""
    t = escape(text or "")
    t = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", t)
    t = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"<em>\1</em>", t)
    t = re.sub(r"`([^`]+)`", r"<code>\1</code>", t)

    def link(m):
        url = safe_url(m.group(2).replace("&amp;", "&"))
        return f'<a href="{escape(url, quote=True)}" rel="noopener noreferrer nofollow">{m.group(1)}</a>' if url else m.group(0)
    return _LINK.sub(link, t)


_IMG_EXT = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif"}


def asset_file(base_dir: Path | None, rel: str) -> Path | None:
    """Activo de una imagen del documento, SOLO dentro de `base_dir` (sin «..», sin rutas absolutas) y con extensión de imagen."""
    if base_dir is None or not rel or Path(rel).is_absolute() or ".." in Path(rel).parts:
        return None
    f = (Path(base_dir) / rel)
    try:
        f.resolve().relative_to(Path(base_dir).resolve())
    except ValueError:
        return None
    return f if f.is_file() and f.suffix.lower() in _IMG_EXT else None


def to_markdown(spec: dict, warnings: list[str] | None = None) -> str:
    out = []
    first = (spec.get("blocks") or [{}])[0]
    dup = first.get("type") == "heading" and str(first.get("text", "")).strip() == str(spec.get("title", "")).strip()
    if spec.get("title") and spec.get("show_title", True) and not dup:     # mismo criterio que DOCX/PDF (render.py: show_title=True por defecto); antes el md lo omitía
        out.append("# " + spec["title"])
    for b in render.printable_blocks(spec, ("callout",)):
        t = b["type"]
        if t == "callout":
            out.append("\n".join("> " + ln for ln in b.get("text", "").split("\n")))
        elif t == "heading":
            out.append("#" * b.get("level", 1) + " " + b.get("text", ""))
        elif t == "paragraph":
            out.append(b.get("text", ""))
        elif t == "code":
            out.append("```" + b.get("language", "") + "\n" + b.get("text", "") + "\n```")
        elif t == "list":
            its = b.get("items", [])
            items = [(i if isinstance(i, str) else item_text(i), 0 if isinstance(i, str) else min(6, max(0, int(i.get("level", 0) or 0)))) for i in its]
            out.append("\n".join("  " * lv + (f"{n}. " if b.get("ordered") else "- ") + i for n, (i, lv) in enumerate(items, 1)))
        elif t == "table":
            hdr = [str(h) for h in (b.get("header") or [])]
            rows = b.get("rows", [])
            esc = lambda c: "" if c is None else str(c).replace("|", "\\|")        # noqa: E731
            ncol = max([len(hdr)] + [len(r) for r in rows] + [1])
            if not hdr:                                    # ART2-003: una tabla sin cabecera se perdía entera
                hdr = [""] * ncol
            out.append("| " + " | ".join(esc(h) for h in hdr) + " |\n|" + "---|" * len(hdr) + "\n" + "\n".join(
                "| " + " | ".join(esc(c) for c in r) + " |" for r in rows))
        elif t == "image":                                 # ART2-003: antes se descartaba en silencio
            out.append(f"![{(b.get('alt') or '').replace(']', ')')}](assets/{b.get('path', '')})")
            if warnings is not None:
                warnings.append(f"imagen «{b.get('path', '')}» referenciada como assets/…, no incrustada (el zip o el paquete la llevan)")
        elif t == "page_break":
            out.append("---")
    return "\n\n".join(out) + "\n"


def to_html(spec: dict, base_dir: Path | None = None, warnings: list[str] | None = None) -> str:
    import base64
    h = []
    st = _ds.from_content(spec.get("theme"))
    blocks = spec["blocks"]
    ids = {b["id"]: i for i, b in enumerate(blocks) if b.get("id")}
    refs = {}
    notes = [b for b in blocks if b["type"] == "footnote"]
    for number, note in enumerate(notes, 1):
        if note.get("source") in ids:
            refs.setdefault(ids[note["source"]], []).append(number)
    number = 0
    has_index = any(b["type"] == "toc" for b in blocks)
    for i, b in enumerate(blocks):
        t = b["type"]
        if i in refs or (has_index and t == "heading"):
            h.append(f'<span id="block-{i}"></span>')
        if t == "toc":
            h.append("<nav><ol>")
            for j, entry in enumerate(blocks):
                if entry["type"] == "heading":
                    h.append(f'<li><a href="#block-{j}">{escape(entry.get("text", ""))}</a></li>')
            h.append("</ol></nav>")
        elif t == "footnote":
            number += 1
            target = ids.get(b.get("source"))
            label = str(number) if target is None else f'<a href="#block-{target}">{number}</a>'
            h.append(f'<aside id="note-{number}">[{label}] {_inline_html(b.get("text", ""))}</aside>')
        elif t == "heading":
            n = min(3, max(1, int(b.get("level", 1))))
            h.append(f"<h{n}>{_inline_html(b.get('text', ''))}</h{n}>")
        elif t == "paragraph":
            h.append(f"<p>{_inline_html(b.get('text', ''))}</p>")
        elif t == "callout":
            borde, fondo, texto = docs_engine.tone_colors(st or _ds.resolve("swiss_minimal"), b.get("tone", "info"))
            h.append(f'<aside style="border-left:4px solid {borde};background:{fondo};color:{texto};padding:.8em 1em;margin:1.2em 0">{_inline_html(b.get("text", ""))}</aside>')
        elif t == "chart":
            lienzo = scene.chart_board(b["chart"], st or _ds.resolve("swiss_minimal"), lang=str(spec.get("lang") or "es")[:2])
            svg = layers.svg_from_board(lienzo).replace(' width="800" height="420"', ' style="width:100%;height:auto" aria-hidden="true"', 1)
            hd, filas = render.chart_rows(b["chart"])
            h.append("<figure>" + (f"<figcaption><strong>{escape(b['text'])}</strong></figcaption>" if b.get("text") else "") + svg
                     + "<details><summary>·</summary><table><tr>" + "".join(f"<th>{escape(x)}</th>" for x in hd) + "</tr>"
                     + "".join("<tr>" + "".join(f"<td>{escape(x)}</td>" for x in f) + "</tr>" for f in filas) + "</table></details></figure>")
        elif t == "code":
            h.append(f"<pre><code>{escape(b.get('text', ''))}</code></pre>")
        elif t == "list":
            tag = "ol" if b.get("ordered") else "ul"
            lis = "".join(f"<li>{_inline_html(i if isinstance(i, str) else item_text(i))}</li>" for i in b.get("items", []))
            h.append(f"<{tag}>{lis}</{tag}>")
        elif t == "table":
            hd = "".join(f"<th>{_inline_html(str(c))}</th>" for c in b.get("header", []))
            rw = "".join("<tr>" + "".join(f"<td>{_inline_html('' if c is None else str(c))}</td>" for c in r) + "</tr>" for r in b.get("rows", []))
            h.append(f"<table><thead><tr>{hd}</tr></thead><tbody>{rw}</tbody></table>")
        elif t == "image":                                   # ART2-003: incrustada (data:), sin peticiones externas
            f = asset_file(base_dir, str(b.get("path", "")))
            if f is not None:
                h.append(f'<img alt="{escape(str(b.get("alt", "")), quote=True)}" src="data:{_IMG_EXT[f.suffix.lower()]};base64,'
                         f'{base64.b64encode(f.read_bytes()).decode()}">')
            else:
                h.append(f'<p><em>[imagen no disponible: {escape(str(b.get("alt") or b.get("path", "")))}]</em></p>')
                if warnings is not None:
                    warnings.append(f"imagen «{b.get('path', '')}» no encontrada: se dejó un marcador")
        elif t == "page_break":
            h.append("<hr>")
        for n in refs.get(i, []):
            h.append(f'<sup><a href="#note-{n}">[{n}]</a></sup>')
    th = spec.get("theme") or {}                                # ART2-016: el esquema valida #rrggbb; se revalida aquí
    ok = lambda k: th.get(k) if re.fullmatch(r"#[0-9a-fA-F]{6}", str(th.get(k, ""))) else None   # noqa: E731
    css = ""
    for key, selector in (("font_body", "body"), ("font_headings", "h1,h2,h3")):
        name = spec.get(key, "system")
        if name in schemas.DOC_FONTS and name != "system":
            fallback = "serif" if name in ("Georgia", "Palatino") else "monospace" if name == "Menlo" else "sans-serif"
            css += f"{selector}{{font-family:{name},{fallback}}}"
        elif key == "font_headings" and spec.get("font_body") in schemas.DOC_FONTS:
            css += "h1,h2,h3{font-family:system-ui,sans-serif}"
    if ok("background") or ok("text"):
        css += "body{" + (f"background:{ok('background')};" if ok("background") else "") + (f"color:{ok('text')};" if ok("text") else "") + "}"
    if ok("primary"):
        css += f"h1,h2,h3{{color:{ok('primary')}}}"
    if st:                                                      # con tema: la hoja de estilo sale de los tokens
        css = (":root{" + ";".join(f"{k}:{v}" for k, v in _ds.css_tokens(st).items()) + "}body{max-width:44rem;margin:0 auto;padding:clamp(1.5rem,5vw,4rem) 1.25rem;background:var(--background);"
               "color:var(--text);font-family:var(--font-body);line-height:1.6;overflow-wrap:break-word}h1,h2,h3{font-family:var(--font-heading);line-height:1.2;margin:1.8em 0 .5em}h1{color:var(--primary)}"
               "a{color:var(--primary)}table{border-collapse:collapse;width:100%;display:block;overflow-x:auto}th{background:var(--surface);text-align:left}th,td{padding:.5em .7em;border-bottom:1px solid var(--border)}"
               "pre{background:var(--surface);padding:1em;overflow-x:auto}figure{margin:1.5em 0}summary{color:var(--muted);cursor:pointer}img{max-width:100%}")
    style = f"<style>{css}</style>" if css else ""
    title = escape(spec.get("title") or "Documento")          # AUD-FILES-06: nunca <title> vacío ni sin viewport
    return (f'<!doctype html><html lang="{escape(spec.get("lang", "es"))}"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            f"<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; img-src data:; style-src 'unsafe-inline'\">"
            f"<title>{title}</title>{style}</head><body>" + "".join(h) + "</body></html>")


class Docs(Kind):
    name, label, formats = "docs", "Documento", ("md", "html", "docx", "pdf", "json")
    empty_template = "blank"
    templates = {
        "blank": {"title": "Documento sin título", "blocks": [{"type": "paragraph", "text": ""}]},
        "informe": {"title": "Informe", "blocks": [
            {"type": "heading", "level": 1, "text": "Resumen"}, {"type": "paragraph", "text": "Escribe aquí el resumen."},
            {"type": "heading", "level": 1, "text": "Detalle"}, {"type": "list", "items": ["Punto uno", "Punto dos"]}]},
        "acta": {"title": "Acta de reunión", "blocks": [
            {"type": "heading", "level": 1, "text": "Asistentes"}, {"type": "list", "items": ["Nombre"]},
            {"type": "heading", "level": 1, "text": "Acuerdos"}, {"type": "list", "ordered": True, "items": ["Acuerdo"]}]},
    }

    def validate(self, content) -> dict:
        if not isinstance(content, dict):
            raise ValueError("el contenido de un documento debe ser un objeto {title, blocks}")
        errs = schemas.validate(content, schemas.DOC_SPEC)
        if errs:
            raise ValueError("documento no válido: " + "; ".join(errs[:3]))
        import json
        if len(json.dumps(content, ensure_ascii=False)) > MAX_DOC_BYTES:
            raise ValueError("el documento pesa más de 2 MB")
        if sum(b["type"] == "toc" for b in content["blocks"]) > 1:
            raise ValueError("El documento ya tiene un índice")
        ids = [b["id"] for b in content["blocks"] if b.get("id")]
        if len(ids) != len(set(ids)):
            raise ValueError("documento no válido: hay ids de bloque repetidos")
        return content

    def expand_ops(self, content: dict, ops: list[dict]) -> list[dict]:
        """ART2-006. Además de set/add/remove admite: `block_set {id, value|fields}`, `block_insert {after, block}`, `block_delete {id}`,
        `block_move {id, after}`, `blocks_ensure_ids` y rutas `/blocks/<id>/campo`. Todo se traduce a índices SOBRE EL CONTENIDO ACTUAL, así que
        un parche con una revisión vieja sigue apuntando al bloque correcto aunque otros se hayan insertado, borrado o movido antes.
        Un documento sin ids (antiguo) no se toca: las operaciones por id piden antes `blocks_ensure_ids`."""
        import copy
        from app.artifacts import patch as _patch
        blocks = content.get("blocks", [])
        id_mode = has_ids(blocks)
        if not id_mode and not any(isinstance(o, dict) and (o.get("op") in BLOCK_OPS or _id_path(o.get("path"))) for o in ops):
            return ops                                          # documento antiguo y operaciones de siempre: sin cambios
        ids = [b.get("id") for b in blocks]
        out: list[dict] = []
        pending: list[dict] = []
        work = {"doc": None}

        def idx(i) -> int:
            if not isinstance(i, str) or not i:
                raise ValueError("falta el id del bloque")
            if i not in ids:
                raise BlockGone(f"el bloque «{i}» no existe (¿lo borró otra edición? vuelve a leer el documento)")
            return ids.index(i)

        def after_pos(a) -> int:                               # posición de inserción tras el bloque `a` (None/«start» = al principio)
            return 0 if a in (None, "", "start") else (len(ids) if a == "end" else idx(a) + 1)

        def emit(o: dict) -> None:
            out.append(o)
            pending.append(o)

        def current_doc() -> dict:                             # el documento con lo ya emitido en este lote
            if work["doc"] is None:
                work["doc"] = copy.deepcopy(content)
            if pending:
                work["doc"] = _patch.apply_ops(work["doc"], pending)
                pending.clear()
            return work["doc"]

        def current_block(i: str) -> dict:
            return copy.deepcopy(current_doc()["blocks"][idx(i)])

        for o in ops:
            if not isinstance(o, dict):
                out.append(o)
                continue
            op = o.get("op")
            if op == "blocks_ensure_ids":
                nb = ensure_ids(blocks)
                emit({"op": "set", "path": "/blocks", "value": nb})
                ids = [b["id"] for b in nb]
                id_mode = True
                continue
            if op in ("block_set", "block_insert", "block_delete", "block_move") and not id_mode:
                raise ValueError("este documento aún no tiene ids de bloque: usa antes «blocks_ensure_ids»")
            if op == "block_set":
                i = idx(o.get("id"))
                if isinstance(o.get("fields"), dict) and o["fields"]:
                    cur = current_block(ids[i])
                    for k, v in o["fields"].items():
                        if k == "id":
                            raise ValueError("el id de un bloque no se cambia")
                        emit({"op": "set" if k in cur else "add", "path": f"/blocks/{i}/{k}", "value": v})
                elif isinstance(o.get("value"), dict):
                    v = {k: x for k, x in o["value"].items() if k != "id"}
                    emit({"op": "set", "path": f"/blocks/{i}", "value": {**v, "id": ids[i]}})
                else:
                    raise ValueError("block_set necesita «value» (bloque entero) o «fields» (campos sueltos)")
            elif op == "block_insert":
                b = o.get("block")
                if not isinstance(b, dict):
                    raise ValueError("block_insert necesita «block»")
                pos = after_pos(o.get("after"))
                nid = b.get("id") if isinstance(b.get("id"), str) and b.get("id") not in ids else new_block_id(set(ids))
                emit({"op": "add", "path": f"/blocks/{pos}", "value": {**b, "id": nid}})
                ids.insert(pos, nid)
            elif op == "block_delete":
                i = idx(o.get("id"))
                emit({"op": "remove", "path": f"/blocks/{i}"})
                del ids[i]
            elif op == "block_move":
                i = idx(o.get("id"))
                blk = current_block(ids[i])
                emit({"op": "remove", "path": f"/blocks/{i}"})
                moved = ids.pop(i)
                pos = after_pos(o.get("after"))
                emit({"op": "add", "path": f"/blocks/{pos}", "value": blk})
                ids.insert(pos, moved)
            else:
                path = o.get("path")
                parts = _patch.split_path(path) if isinstance(path, str) and path.startswith("/") else []
                if len(parts) >= 2 and parts[0] == "blocks" and not parts[1].isdigit() and parts[1] != "-":
                    if not id_mode:
                        raise ValueError("este documento aún no tiene ids de bloque: usa antes «blocks_ensure_ids»")
                    parts = [parts[0], str(idx(parts[1]))] + parts[2:]
                    o = {**o, "path": "/" + "/".join(p.replace("~", "~0").replace("/", "~1") for p in parts)}
                if len(parts) == 1 and parts[0] == "blocks" and op == "set" and id_mode and isinstance(o.get("value"), list):
                    o = {**o, "value": reassign_ids(current_doc()["blocks"], o["value"])}
                    ids = [b["id"] for b in o["value"]]
                elif id_mode and len(parts) == 2 and parts[0] == "blocks" and (parts[1].isdigit() or parts[1] == "-"):
                    if op == "add" and isinstance(o.get("value"), dict):
                        nid = o["value"].get("id") if o["value"].get("id") not in ids and BLOCK_ID.match(str(o["value"].get("id") or "")) else new_block_id(set(ids))
                        o = {**o, "value": {**o["value"], "id": nid}}
                        (ids.append(nid) if parts[1] == "-" else ids.insert(min(int(parts[1]), len(ids)), nid))
                    elif op == "remove" and int(parts[1]) < len(ids):
                        del ids[int(parts[1])]
                    elif op == "set" and isinstance(o.get("value"), dict) and parts[1].isdigit() and int(parts[1]) < len(ids):
                        o = {**o, "value": {**{k: v for k, v in o["value"].items() if k != "id"}, "id": ids[int(parts[1])]}}
                emit(o)
        return out

    def from_markdown(self, md: str, title: str = "") -> dict:
        spec = from_markdown.to_docspec(md, title or "Documento")
        return self.validate({"title": spec.get("title") or title or "Documento", "blocks": spec["blocks"] or [{"type": "paragraph", "text": ""}]})

    def export(self, art: dict, fmt: str, directory: Path):
        self._check_fmt(fmt)
        from app.docspec.schema import xml_safe
        spec = xml_safe(art["content"])            # AUD-FILES-04: controles C0 (\x07, \x1b…) rompían docx/pptx/xlsx
        name = safe_name(art["title"], fmt)
        if fmt == "json":
            import json
            return json.dumps(spec, ensure_ascii=False, indent=1).encode("utf-8"), "application/json", name
        # El título de muestra no debe imprimirse sobre el encabezado real.
        # La copia JSON conserva la especificación original para reimportarla.
        first = (spec.get("blocks") or [{}])[0]
        if (spec.get("title") == self.templates["blank"]["title"] and first.get("type") == "heading"
                and first.get("level", 1) == 1 and str(first.get("text", "")).strip()):
            spec = dict(spec, title=first["text"].strip(), show_title=False)
        assets = Path(directory) / "assets"
        ws: list[str] = []
        if fmt == "md":
            data = to_markdown(spec, ws).encode("utf-8")
            self.validate(from_markdown.to_docspec(data.decode("utf-8"), spec.get("title", "")) | {"title": spec.get("title", "x")})
            export_fidelity.finish("docs", spec, "md", data, warnings=ws)
            return data, "text/markdown; charset=utf-8", name
        if fmt == "html":
            data = to_html(spec, assets, ws).encode("utf-8")
            from lxml import html as lh
            lh.fromstring(data)                                                   # se reabre: tiene que ser HTML bien formado
            from app.artifacts import artifact_package
            artifact_package.assert_self_contained(data)                          # ART2-019: sin peticiones externas
            export_fidelity.finish("docs", spec, "html", data, warnings=ws)
            return data, "text/html; charset=utf-8", name
        for b_ in spec["blocks"]:                                                 # ART2-003: una imagen que falta se avisa, no desaparece
            if b_.get("type") == "image" and asset_file(assets, str(b_.get("path", ""))) is None:
                ws.append(f"imagen «{b_.get('path', '')}» no encontrada o no admitida: omitida en el {fmt.upper()}")
        motor = ""
        with tempfile.TemporaryDirectory(prefix="andromeda-art-") as d:
            p = Path(d) / name
            if fmt == "docx":                                                     # las imágenes del documento son assets del artefacto
                docs_engine.render_docx(spec, p, _ds.from_content(spec.get("theme")), base_dir=assets)
            else:
                motor = docs_engine.render_pdf(spec, p, _ds.from_content(spec.get("theme")), base_dir=assets)
            data = p.read_bytes()
        try:
            if fmt == "docx":
                from docx import Document
                if not Document(io.BytesIO(data)).paragraphs and not spec["blocks"]:
                    raise ExportError("el DOCX salió vacío")
            else:
                from pypdf import PdfReader
                if len(PdfReader(io.BytesIO(data)).pages) < 1:
                    raise ExportError("el PDF salió sin páginas")
                from app.artifacts import export_map
                if spec.get("theme", {}).get("system") and motor != "typst":
                    ws.append("PDF con el maquetador básico: instala el complemento Typst para la portada, el índice y las notas al pie")
                ws += [] if motor == "typst" else render.aviso_glifos(export_map.source_texts("docs", spec))
        except ExportError:
            raise
        except Exception as exc:                                                  # noqa: BLE001
            raise ExportError(f"el {fmt.upper()} generado no se pudo reabrir: {type(exc).__name__}") from exc
        export_fidelity.finish("docs", spec, fmt, data, warnings=ws,
                               tail=(spec.get("title", ""), *(str(b.get("text", "")) for b in spec["blocks"] if b["type"] == "footnote")) if motor == "typst" else ())
        mime = {"docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "pdf": "application/pdf"}[fmt]
        return data, mime, name


register(Docs())
