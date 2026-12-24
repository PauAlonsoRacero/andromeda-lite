"""slides.py — ART-03: presentación = SlideSpec (core/docgen). Genera desde un esquema, exporta PPTX, PDF y HTML reabriéndolos.

ART2-002: el PDF lo maqueta `artifacts/slide_pdf.py` (ajuste de línea, tamaño adaptativo, paginación, gráficos) y se verifica por texto.
ART2-014: patrón maestro por tema (`theme.master`), imágenes como ACTIVOS referenciados por hash (`image_ref`) en vez de data URI en el JSON
(cada revisión del historial guarda unos 100 bytes por imagen, no megabytes) y PPTX/PDF/HTML verificados por contenido contra la vista.
ART2-019: formato `html` autocontenido (sin scripts ni peticiones externas, CSP restrictiva).
"""
from __future__ import annotations

import base64
import hashlib
import io
import re
import tempfile
from html import escape
from pathlib import Path

from app.artifacts import export_fidelity, export_map, slide_pdf, slide_view
from app.artifacts.kinds import ExportError, Kind, register, safe_name
from app.docspec.pipeline import render, schemas
from app.environments import design_system, slides_engine, slides_touying

THEMES = {
    "claro": {"primary": "#3B5BDB", "background": "#FFFFFF", "text": "#1F2937", "master": "claro"},
    "oscuro": {"primary": "#74C0FC", "background": "#111827", "text": "#F3F4F6", "master": "oscuro"},
    "sobrio": {"primary": "#0B7285", "background": "#F8F9FA", "text": "#212529", "master": "sobrio"},
}
_EXT = {"image/png": "png", "image/jpeg": "jpg", "image/gif": "gif", "image/webp": "webp"}
_DATA_URI = re.compile(r"^data:(image/(?:png|jpeg|gif|webp));base64,([A-Za-z0-9+/=]+)$")


def from_outline(title: str, outline: list, theme: str = "claro") -> dict:
    """Esquema → diapositivas: [{"title": "...", "bullets": ["..."], "notes": "..."}] (o textos sueltos). Portada + una por entrada."""
    slides = [{"layout": "title", "title": str(title)[:120] or "Presentación"}]
    if not isinstance(outline, list):
        raise ValueError("outline debe ser una lista de diapositivas")
    for it in outline[:59]:
        if isinstance(it, str):
            it = {"title": it}
        if not isinstance(it, dict):
            raise ValueError("cada diapositiva debe tener título y contenido")
        bullets = it.get("bullets")
        if isinstance(bullets, str):
            bullets = [line.strip() for line in bullets.splitlines() if line.strip()]
        if bullets is not None and not isinstance(bullets, list):
            raise ValueError("bullets debe ser una lista de ideas o texto")
        s = {"layout": "bullets" if bullets else "section", "title": str(it.get("title", ""))[:120] or "Sin título"}
        if bullets:
            s["bullets"] = [str(b)[:160] for b in bullets[:8]]
        if it.get("notes"):
            s["notes"] = str(it["notes"])[:2000]
        slides.append(s)
    return {"title": str(title)[:200] or "Presentación", "theme": dict(THEMES.get(theme, THEMES["claro"])), "slides": slides[:60]}


# ── ART2-014: imágenes como activos referenciados por hash ────────────────────────────────────────────────────────────────────────
def externalize_images(content: dict, put_asset) -> tuple[dict, int]:
    """ADAPTADOR fino con el ciclo de vida de activos (ART2-020/021): `put_asset(nombre, bytes) -> ficha` es `ArtifactStore.add_asset(aid, …)`.
    Sustituye cada `image` (data URI) por `image_ref {asset, sha256}`; la misma imagen en varias diapositivas es UN activo (nombre por hash).
    Devuelve (contenido nuevo, nº de imágenes movidas). Un data URI que no es una imagen válida se RECHAZA (ValueError), no se arregla."""
    import copy
    out = copy.deepcopy(content)
    moved = 0
    for s in out.get("slides", []):
        img = s.get("image")
        if not img:
            continue
        m = _DATA_URI.match(str(img))
        if not m:
            raise ValueError("imagen de diapositiva no válida (se espera data:image/png|jpeg|gif|webp;base64,…)")
        raw = base64.b64decode(m.group(2))
        from PIL import Image
        try:
            Image.open(io.BytesIO(raw)).verify()
        except Exception as exc:                                                    # noqa: BLE001
            raise ValueError(f"la imagen no se puede abrir: {type(exc).__name__}") from exc
        sha = hashlib.sha256(raw).hexdigest()
        name = f"slide-{sha[:16]}.{_EXT[m.group(1)]}"
        put_asset(name, raw)
        s["image_ref"] = {"asset": name, "sha256": sha}
        del s["image"]
        moved += 1
    return out, moved


def history_cost(content: dict) -> int:
    """Bytes que una revisión de este contenido añade al historial (JSON canónico)."""
    import json
    return len(json.dumps(content, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


# ── HTML autocontenido (ART2-019) ──────────────────────────────────────────────────────────────────────────────────────────────────
_CSS = (":root{--p:@P@;--bg:@B@;--fg:@T@}*{box-sizing:border-box}body{margin:0;background:#888;font:16px/1.4 system-ui,sans-serif}"
        ".slide{position:relative;width:min(100vw,1280px);aspect-ratio:16/9;margin:16px auto;padding:4% 5%;background:var(--bg);color:var(--fg);overflow:hidden}"
        ".slide h2{margin:0 0 .6em;color:var(--p);font-size:2.2em}.slide.big h2{font-size:3em;margin-top:18%}.slide .sub{font-size:1.5em}"
        ".slide ul{margin:0;padding-left:1.2em;font-size:1.4em}.cols{display:grid;grid-template-columns:1fr 1fr;gap:3em}.q{font-size:2em;margin:1em}"
        "table{border-collapse:collapse;width:100%}td,th{border:1px solid currentColor;padding:.3em .5em;text-align:left}th{background:rgba(127,127,127,.2)}"
        "img{max-width:100%;max-height:70%;display:block;margin:0 auto}.ft{position:absolute;left:5%;bottom:2%;font-size:.7em;opacity:.7}"
        ".m-top:before,.m-bottom:before{content:'';position:absolute;left:0;right:0;height:1.5%;background:var(--p)}.m-top:before{top:0}.m-bottom:before{bottom:0}"
        ".m-left:before{content:'';position:absolute;left:0;top:0;bottom:0;width:1.4%;background:var(--p)}"
        "@media print{body{background:none}.slide{margin:0;width:100%;page-break-after:always}}@page{size:landscape}")


_CSS_THEMED = ("body{margin:0;background:var(--surface);font-family:var(--font-body)}.slide{width:min(100vw,1280px);margin:16px auto;background:var(--background)}.slide svg{display:block;width:100%;height:auto}"
               ".sr{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)}@media print{.slide{margin:0;width:100%;break-after:page}}@page{size:1280px 720px;margin:0}")


def _html_themed(spec: dict, assets_dir: Path | None) -> str:
    """Con tema: cada diapositiva es el mismo dibujo que en el visor, y al lado su texto para lectores de pantalla y para copiar."""
    st = slide_view.style(spec)
    svgs = slides_engine.to_svgs(slide_view.items(spec, assets_dir), st, lang=spec.get("lang", "es"), footer=slide_view.footer(spec))
    css = ":root{" + ";".join(f"{k}:{v}" for k, v in design_system.css_tokens(st).items()) + "}" + _CSS_THEMED
    cuerpo = "".join(f'<section class="slide" data-n="{n}"><div aria-hidden="true">{svg}</div><div class="sr">' + "".join(f"<p>{escape(t)}</p>" for t in export_map.slide_texts(s, True)) + "</div></section>"
                     for n, (svg, s) in enumerate(zip(svgs, spec["slides"], strict=True), 1))
    return (f'<!doctype html><html lang="{escape(spec.get("lang", "es"))}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; img-src data:; style-src 'unsafe-inline'\">"
            f"<title>{escape(str(spec.get('title') or 'Presentación'))}</title><style>{css}</style></head><body>{cuerpo}</body></html>")


def to_html(spec: dict, assets_dir: Path | None = None) -> str:
    if slide_view.themed(spec):
        try:
            return _html_themed(spec, assets_dir)
        except ValueError as exc:
            raise ExportError(str(exc)) from exc
    th = {"primary": "#3B5BDB", "background": "#FFFFFF", "text": "#1F2937", **(spec.get("theme") or {})}
    master = render.resolve_master(th)
    total = len(spec["slides"])
    parts = []
    for n, s in enumerate(spec["slides"], 1):
        lay = s["layout"]
        body = ""
        if lay in ("title", "section") and s.get("subtitle"):
            body = f'<p class="sub">{escape(s["subtitle"])}</p>'
        elif lay == "bullets":
            body = "<ul>" + "".join(f"<li>{escape(str(b))}</li>" for b in s.get("bullets") or []) + "</ul>"
        elif lay == "two_columns":
            body = '<div class="cols">' + "".join("<ul>" + "".join(f"<li>{escape(str(b))}</li>" for b in s.get(k) or []) + "</ul>" for k in ("left", "right")) + "</div>"
        elif lay == "quote":
            body = f'<blockquote class="q">«{escape(str(s.get("quote", "")))}»</blockquote>'
        elif lay == "table":
            tb = s.get("table") or {}
            head = "<thead><tr>" + "".join(f"<th>{escape(str(h))}</th>" for h in tb.get("header") or []) + "</tr></thead>" if tb.get("header") else ""
            body = f"<table>{head}<tbody>" + "".join("<tr>" + "".join(f"<td>{escape('' if c is None else str(c))}</td>" for c in r) + "</tr>" for r in tb.get("rows") or []) + "</tbody></table>"
        elif lay == "chart":                                              # degradado declarado: tabla de datos, sin gráfico
            ch = s.get("chart") or {}
            ser = ch.get("series") or []
            cats = ch.get("categories") or []
            def val(x, i):
                v = x.get("values") or []
                return str(v[i]) if i < len(v) else ""
            body = ("<table><thead><tr><th></th>" + "".join(f"<th>{escape(str(x.get('name', '')))}</th>" for x in ser) + "</tr></thead><tbody>"
                    + "".join(f"<tr><th>{escape(str(c))}</th>" + "".join(f"<td>{escape(val(x, i))}</td>" for x in ser) + "</tr>" for i, c in enumerate(cats)) + "</tbody></table>")
        elif lay == "image" and (s.get("image") or s.get("image_ref")):      # sin imagen todavía: solo el título (no bloquea la exportación)
            raw = render.slide_image_bytes(s, assets_dir)
            if raw is None:
                raise ExportError(f"la imagen de la diapositiva {n} no se pudo leer (activo ausente, hash distinto o datos no válidos)")
            from PIL import Image
            with Image.open(io.BytesIO(raw)) as im:
                mime = Image.MIME.get(im.format, "image/png")
            if mime not in _EXT:
                raise ExportError(f"formato de imagen no admitido en la diapositiva {n}: {mime}")
            body = f'<img alt="" src="data:{mime};base64,{base64.b64encode(raw).decode()}">'
        foot = render.master_footer(spec, s, n, total)
        parts.append(f'<section class="slide m-{master["bar"]}{" big" if lay in ("title", "section") else ""}" data-n="{n}"><h2>{escape(str(s.get("title", "")))}</h2>{body}'
                     + (f'<div class="ft">{escape(foot)}</div>' if foot else "") + "</section>")
    css = _CSS.replace("@P@", th["primary"]).replace("@B@", th["background"]).replace("@T@", th["text"])
    return ('<!doctype html><html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; img-src data:; style-src 'unsafe-inline'\">"
            f"<title>{escape(str(spec.get('title') or 'Presentación'))}</title><style>{css}</style></head><body>" + "".join(parts) + "</body></html>")


class Slides(Kind):
    name, label, formats = "slides", "Presentación", ("pptx", "pdf", "html", "json")
    templates = {
        "blank": {"title": "Presentación", "theme": dict(THEMES["claro"]), "slides": [{"layout": "title", "title": "Título", "subtitle": "Subtítulo"}]},
        "propuesta": from_outline("Propuesta", [{"title": "Contexto", "bullets": ["Situación", "Problema"]}, {"title": "Propuesta", "bullets": ["Qué", "Cómo"]},
                                                  {"title": "Siguientes pasos", "bullets": ["Decidir", "Empezar"]}]),
        "empty": {"title": "Presentación", "theme": dict(THEMES["claro"]), "slides": []},
    }

    def validate(self, content) -> dict:
        if not isinstance(content, dict):
            raise ValueError("el contenido de una presentación debe ser un objeto {title, slides}")
        vacia = content.get("slides") == []                # presentación recién abierta: lo demás se comprueba igual
        errs = schemas.validate({**content, "slides": [{"layout": "title", "title": "-"}]} if vacia else content, schemas.SLIDE_SPEC)
        if errs:
            raise ValueError("presentación no válida: " + "; ".join(errs[:3]))
        return content

    def expand_ops(self, content, ops):
        """`move_slide {from,to}` además de set/add/remove."""
        out = []
        for o in ops:
            if isinstance(o, dict) and o.get("op") == "move_slide":
                a, b = int(o["from"]), int(o["to"])
                n = len(content["slides"])
                if not (0 <= a < n and 0 <= b < n):
                    raise ValueError("move_slide: índices fuera de rango")
                s = content["slides"][a]
                out += [{"op": "remove", "path": f"/slides/{a}"}, {"op": "add", "path": f"/slides/{b}", "value": s}]
            else:
                out.append(o)
        return out

    def export(self, art: dict, fmt: str, directory: Path):
        self._check_fmt(fmt)
        from app.docspec.schema import xml_safe
        if not art["content"]["slides"] and fmt != "json":
            raise ExportError("la presentación está vacía: añade una diapositiva antes de exportar")
        spec = xml_safe(art["content"])            # AUD-FILES-04: controles C0 (\x07, \x1b…) rompían docx/pptx/xlsx
        name = safe_name(art["title"], fmt)
        assets = Path(directory) / "assets"
        if fmt == "json":
            import json
            return json.dumps(spec, ensure_ascii=False, indent=1).encode("utf-8"), "application/json", name
        n = len(spec["slides"])
        con_tema = slide_view.themed(spec)
        vacias = [f"diapositiva {i}: sin imagen (se exporta solo el título)" for i, s in enumerate(spec["slides"], 1)
                  if s.get("layout") == "image" and not s.get("image") and not s.get("image_ref")]
        if fmt == "pptx":
            with tempfile.TemporaryDirectory(prefix="andromeda-art-") as d:
                p = Path(d) / name
                try:
                    if con_tema:
                        p.write_bytes(slides_engine.to_pptx(slide_view.items(spec, assets), slide_view.style(spec), title=spec["title"], lang=spec.get("lang", "es"), footer=slide_view.footer(spec)))
                    else:
                        render.render_pptx(spec, p, assets_dir=assets)
                except ExportError:
                    raise
                except ValueError as exc:
                    raise ExportError(str(exc)) from exc
                data = p.read_bytes()
            try:
                from pptx import Presentation
                prs = Presentation(io.BytesIO(data))
                got = len(prs.slides)
                notes = sum(1 for sl in prs.slides if sl.has_notes_slide and sl.notes_slide.notes_text_frame.text.strip())
            except Exception as exc:                                              # noqa: BLE001
                raise ExportError(f"el PPTX generado no se pudo reabrir: {type(exc).__name__}") from exc
            if got != n:
                raise ExportError(f"el PPTX tiene {got} diapositivas y debía tener {n}")
            if notes != sum(bool(s.get("notes")) for s in spec["slides"]):
                raise ExportError("el PPTX perdió notas del orador")
            malo = slides_engine.problems(data) if con_tema else []
            if malo:
                raise ExportError("el PPTX no es válido: " + "; ".join(malo[:3]))
            export_fidelity.finish("slides", spec, "pptx", data, warnings=vacias)
            return data, "application/vnd.openxmlformats-officedocument.presentationml.presentation", name
        if fmt == "html":
            data = to_html(spec, assets).encode("utf-8")
            from app.artifacts import artifact_package
            artifact_package.assert_self_contained(data)
            export_fidelity.finish("slides", spec, "html", data, warnings=vacias, declared=["gráficos exportados como tabla de datos", "notas del orador no incluidas en el HTML"] if not con_tema and any(s.get("layout") == "chart" for s in spec["slides"]) else ["notas del orador no incluidas en el HTML"])
            return data, "text/html; charset=utf-8", name
        if con_tema:
            return self._pdf_themed(spec, assets, vacias), "application/pdf", name
        data, rep = slide_pdf.render(spec, assets)
        try:
            from pypdf import PdfReader
            got = len(PdfReader(io.BytesIO(data)).pages)
        except Exception as exc:                                                  # noqa: BLE001
            raise ExportError(f"el PDF generado no se pudo reabrir: {type(exc).__name__}") from exc
        if got < n or got != rep["pages"]:
            raise ExportError(f"el PDF tiene {got} páginas y debía tener {rep['pages']} (≥ {n} diapositivas)")
        r = export_fidelity.finish("slides", spec, "pdf", data, warnings=rep["warnings"], declared=rep["declared"], check_text=False)
        r["reductions"] = rep["reductions"]
        r["pages"] = got
        return data, "application/pdf", name

    def _pdf_themed(self, spec: dict, assets: Path, avisos: list[str]) -> bytes:
        """PDF del mismo dibujo que el visor; en modo técnico, el de Touying (con pasos: más páginas que diapositivas)."""
        from pypdf import PdfReader
        tecnico = spec.get("mode") == "technical"
        motor = slides_touying if tecnico and slides_touying.available() else slides_engine
        if tecnico and motor is slides_engine:
            avisos = [*avisos, "modo técnico sin sus complementos (Typst y Touying): sale el PDF normal, sin pasos ni ecuaciones"]
        try:
            data = motor.to_pdf(slide_view.items(spec, assets), slide_view.style(spec), title=spec["title"], lang=spec.get("lang", "es"), footer=slide_view.footer(spec))
            pags = [p.extract_text() or "" for p in PdfReader(io.BytesIO(data)).pages]
        except Exception as exc:                                                  # noqa: BLE001
            raise ExportError(f"no se pudo hacer el PDF: {str(exc)[:200]}") from exc
        n = len(spec["slides"])
        if len(pags) < n or (motor is slides_engine and len(pags) != n):
            raise ExportError(f"el PDF tiene {len(pags)} páginas y debía tener {n}")
        # Los rótulos de un gráfico se saltan o se acortan si no caben en el eje: el resto del texto tiene que estar entero.
        sin_grafico = {**spec, "slides": [{k: v for k, v in s.items() if k != "chart"} for s in spec["slides"]]}
        r = export_fidelity.finish("slides", sin_grafico, "pdf", data, warnings=avisos, check_text=motor is slides_engine)
        r["pages"], r["reductions"] = len(pags), []
        return data


register(Slides())
