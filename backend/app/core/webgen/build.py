"""core/webgen/build.py — render determinista (index.html, styles.css, script.js), comprobador y pase de revisión (P28).

Todo el texto se ESCAPA (un <script> del encargo sale como texto), sin scripts ni hojas externas, rutas relativas.
Comprobador: lang, viewport, h1 único, jerarquía de títulos, alt, contraste WCAG ≥ 4,5, :focus-visible,
prefers-reduced-motion, tamaño total < 500 KB y ninguna URL http(s) externa en recursos.
"""
from __future__ import annotations

import copy
import html
import json
import re
from pathlib import Path

from app.docspec.pipeline.qa import contrast
from app.docspec.pipeline.schemas import validate
from app.core.webgen.spec import REVIEW_SCHEMA, WEB_SPEC

TPL = Path(__file__).parent / "templates"
MAX_BYTES = 500 * 1024
e = html.escape


def _paleta(spec: dict) -> dict:
    p = {c["nombre"].lower(): c["hex"] for c in spec["tokens"]["paleta"]}
    lista = [c["hex"] for c in spec["tokens"]["paleta"]]
    return {"fondo": p.get("fondo", lista[0]), "texto": p.get("texto", lista[1]), "primario": p.get("primario", lista[2]),
            "suave": p.get("suave", lista[3])}


def _seccion(s: dict, alts: dict) -> str:
    c, k = s.get("contenido") or {}, s["componente"]
    t = lambda x: e(str(c.get(x, "")))                       # noqa: E731
    if k == "header":
        enlaces = "".join(f'<a href="{e(str(lnk.get("href", "#")))}">{e(str(lnk.get("texto", "")))}</a> '
                          for lnk in c.get("enlaces", []) if not re.match(r"^\s*(javascript|data):", str(lnk.get("href", "")), re.I))
        return f'<header><div class="contenedor"><strong>{t("marca")}</strong> <nav aria-label="principal">{enlaces}</nav></div></header>'
    if k == "hero":
        return f'<section class="hero"><div class="contenedor"><h1>{t("titulo")}</h1><p>{t("subtitulo")}</p></div></section>'
    if k in ("grid", "cards"):
        items = "".join(f'<article class="card"><h3>{e(str(i.get("titulo", "")))}</h3><p>{e(str(i.get("texto", "")))}</p></article>'
                        for i in c.get("items", []))
        return f'<section><div class="contenedor"><h2>{t("titulo")}</h2><div class="grid">{items}</div></div></section>'
    if k == "form":
        campos = "".join(f'<label for="f{i}">{e(str(f.get("etiqueta", "")))}</label>'
                         f'<input id="f{i}" name="{e(re.sub(r"[^a-z0-9_]", "", str(f.get("nombre", f"campo{i}")).lower()))}" '
                         f'type="{e(f.get("tipo", "text") if f.get("tipo") in ("text", "email", "tel", "number") else "text")}">'
                         for i, f in enumerate(c.get("campos", [])))
        return (f'<section><div class="contenedor"><h2>{t("titulo")}</h2><form action="#" method="post" onsubmit="return false">'
                f'{campos}<button type="submit">{t("boton") or "Enviar"}</button></form></div></section>')
    if k == "footer":
        return f'<footer><div class="contenedor"><small>{t("texto")}</small></div></footer>'
    img = ""
    if c.get("imagen") and not re.match(r"^\s*(https?:|//|javascript:|data:)", str(c["imagen"]), re.I):
        img = f'<img src="{e(str(c["imagen"]))}" alt="{e(str(alts.get(c["imagen"], c.get("alt", ""))))}">'
    return f'<section><div class="contenedor"><h2>{t("titulo")}</h2><p>{t("texto")}</p>{img}</div></section>'


def render(spec: dict, out_dir: Path) -> list[Path]:
    errs = validate(spec, WEB_SPEC)
    if errs:
        raise ValueError("; ".join(errs[:5]))
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    pal, tip = _paleta(spec), spec["tokens"].get("tipografia") or {}
    css = (TPL / "base.css").read_text(encoding="utf-8")
    fuentes = lambda f: (re.sub(r"[^\w\s,\-\"]", "", f) + ", system-ui, sans-serif") if f else "system-ui, sans-serif"   # noqa: E731
    css = css.replace("--c-fondo:#ffffff", f"--c-fondo:{pal['fondo']}").replace("--c-texto:#1f2937", f"--c-texto:{pal['texto']}") \
             .replace("--c-primario:#3b5bdb", f"--c-primario:{pal['primario']}").replace("--c-suave:#f3f4f6", f"--c-suave:{pal['suave']}") \
             .replace('--f-titulos:system-ui,-apple-system,"Segoe UI",Roboto,sans-serif', f"--f-titulos:{fuentes(tip.get('titulos'))}") \
             .replace('--f-cuerpo:system-ui,-apple-system,"Segoe UI",Roboto,sans-serif', f"--f-cuerpo:{fuentes(tip.get('cuerpo'))}") \
             .replace("--esc:1.25", f"--esc:{float(tip.get('escala', 1.25))}").replace("--esp:1rem", f"--esp:{float(spec['tokens'].get('espaciado', 1))}rem")
    if spec.get("layout", {}).get("alineacion") == "centro":
        css += "\n.hero,.contenedor>h2{text-align:center}"
    (out_dir / "styles.css").write_text(css, encoding="utf-8")
    (out_dir / "script.js").write_text("// sin dependencias externas\n", encoding="utf-8")
    lang, alts = spec["accesibilidad"]["lang"], spec["accesibilidad"].get("alt_textos") or {}
    out = [out_dir / "styles.css", out_dir / "script.js"]
    for pg in spec["paginas"]:
        cuerpo = "\n".join(_seccion(s, alts) for s in pg["secciones"])
        if "<h1>" not in cuerpo:                             # un h1 por página siempre
            cuerpo = f'<h1 class="contenedor">{e(pg.get("titulo") or spec["brief"][:80])}</h1>\n' + cuerpo
        doc = (f'<!doctype html>\n<html lang="{e(lang)}">\n<head>\n<meta charset="utf-8">\n'
               f'<meta name="viewport" content="width=device-width, initial-scale=1">\n<title>{e(pg.get("titulo") or spec["brief"][:60])}</title>\n'
               f'<link rel="stylesheet" href="styles.css">\n</head>\n<body>\n<main>\n{cuerpo}\n</main>\n'
               f'<script src="script.js" defer></script>\n</body>\n</html>\n')
        (out_dir / pg["ruta"]).write_text(doc, encoding="utf-8")
        out.append(out_dir / pg["ruta"])
    return out


def check(out_dir: Path, spec: dict | None = None) -> list[str]:
    out_dir = Path(out_dir)
    probs: list[str] = []
    total = sum(p.stat().st_size for p in out_dir.rglob("*") if p.is_file())
    if total > MAX_BYTES:
        probs.append(f"tamaño total {total // 1024} KB > 500 KB")
    css = "".join(p.read_text(encoding="utf-8") for p in out_dir.glob("*.css"))
    if ":focus-visible" not in css:
        probs.append("falta :focus-visible")
    if "prefers-reduced-motion" not in css:
        probs.append("falta @media (prefers-reduced-motion)")
    for p in sorted(out_dir.glob("*.html")):
        h = p.read_text(encoding="utf-8")
        n = p.name
        if not re.search(r'<html[^>]*\slang="[a-z]{2}', h):
            probs.append(f"{n}: falta lang")
        if 'name="viewport"' not in h:
            probs.append(f"{n}: falta viewport")
        if len(re.findall(r"<h1[\s>]", h)) != 1:
            probs.append(f"{n}: debe haber exactamente un h1")
        niveles = [int(x) for x in re.findall(r"<h([1-6])[\s>]", h)]
        if any(b - a > 1 for a, b in zip(niveles, niveles[1:], strict=False)):
            probs.append(f"{n}: la jerarquía de títulos salta niveles")
        if re.search(r"<img(?![^>]*\balt=)[^>]*>", h):
            probs.append(f"{n}: imagen sin alt")
        if re.search(r'(src|href)="(https?:)?//', h) or re.search(r"@import|url\((['\"]?)https?:", css):
            probs.append(f"{n}: recurso externo (http/https)")
    if spec:
        pal = _paleta(spec)
        for a, b, nombre in ((pal["texto"], pal["fondo"], "texto/fondo"), ("#ffffff", pal["primario"], "botón")):
            if contrast(a, b) < 4.5:
                probs.append(f"contraste {nombre} {contrast(a, b):.2f} < 4,5")
    return probs


def _set(d, ruta: str, valor):
    """Aplica un cambio en `a.b.0.c` (solo claves y índices existentes o nuevos al final de un dict)."""
    partes = ruta.split(".")
    cur = d
    for p in partes[:-1]:
        cur = cur[int(p)] if isinstance(cur, list) else cur[p]
    last = partes[-1]
    if isinstance(cur, list):
        cur[int(last)] = valor
    else:
        cur[last] = valor


async def review(spec: dict, encargo: str, model) -> tuple[dict, dict]:
    """El modelo compara plan y encargo → {genericos, cambios}; se aplican UNA vez y solo si el spec sigue siendo válido."""
    r = await model([{"role": "system", "content": "Compara el plan con el encargo. Señala lo genérico (frases de relleno, "
                      "secciones que no sirven a esta audiencia) y propón cambios concretos como {ruta, valor}. Solo JSON."},
                     {"role": "user", "content": f"ENCARGO:\n{encargo}\n\nPLAN:\n{json.dumps(spec, ensure_ascii=False)}"}],
                    {"format": REVIEW_SCHEMA, "temperature": 0})
    try:
        rev = json.loads(r.get("content", "") if isinstance(r, dict) else "")
    except ValueError:
        return spec, {"genericos": [], "cambios": [], "aplicados": 0}
    nuevo = copy.deepcopy(spec)
    aplicados = 0
    for c in rev.get("cambios", [])[:10]:
        prueba = copy.deepcopy(nuevo)
        try:
            _set(prueba, str(c["ruta"]), c["valor"])
        except (KeyError, IndexError, ValueError, TypeError):
            continue
        if not validate(prueba, WEB_SPEC):
            nuevo, aplicados = prueba, aplicados + 1
    return nuevo, {**rev, "aplicados": aplicados}


async def generate(model, encargo: str, out_dir: Path) -> dict:
    """Plan (WebSpec con esquema, un reintento) → revisión UNA vez → construcción → comprobación."""
    msgs = [{"role": "system", "content": "Planifica la web. Devuelve SOLO JSON con este esquema:\n" + json.dumps(WEB_SPEC, ensure_ascii=False)},
            {"role": "user", "content": encargo}]
    spec, errs = None, []
    for intento in (1, 2):
        r = await model(msgs, {"format": WEB_SPEC, "temperature": 0.4})
        raw = r.get("content", "") if isinstance(r, dict) else ""
        try:
            spec = json.loads(raw)
            errs = validate(spec, WEB_SPEC)
        except ValueError as exc:
            errs = [f"JSON inválido: {exc}"]
        if not errs:
            break
        msgs += [{"role": "assistant", "content": raw}, {"role": "user", "content": "Errores:\n- " + "\n- ".join(errs[:15])}]
    if errs:
        return {"ok": False, "errors": errs}
    spec, rev = await review(spec, encargo, model)
    files = render(spec, out_dir)
    return {"ok": True, "files": [str(f) for f in files], "review": rev, "problems": check(out_dir, spec), "spec": spec}
