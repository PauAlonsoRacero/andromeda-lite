"""preview.py — vista previa HTML APROXIMADA de un docx/xlsx/pptx/pdf generado (Fase 3.5).

Se construye a partir del texto extraído (lector aislado), no del renderizado real: sirve para ojear el contenido, no para juzgar el
diseño. Todo va escapado y la página lleva una CSP que prohíbe scripts y red; se muestra siempre el aviso «aproximada».
"""
from __future__ import annotations

import html

BANNER = "Vista previa aproximada: muestra el contenido, no el diseño final. Ábrelo en su aplicación para verlo tal cual."


def preview_html(res: dict) -> str:
    kind = res.get("kind", "")
    parts = []
    for pg in res.get("pages", [])[:200]:
        label = pg.get("name") or f"{'Diapositiva' if kind == 'pptx' else 'Hoja' if kind == 'xlsx' else 'Página'} {pg['n']}"
        body = html.escape(pg["text"][:20_000])
        parts.append(f"<section><h3>{html.escape(str(label))}</h3><pre>{body}</pre></section>")
    warns = "".join(f"<li>{html.escape(w)}</li>" for w in res.get("warnings", []))
    css = ("body{font-family:system-ui,sans-serif;background:#14161c;color:#f2f4f8;margin:0;padding:1rem}"
           ".b{background:#2a334a;border-left:4px solid #5b8def;padding:.6rem 1rem;margin-bottom:1rem;border-radius:4px}"
           "section{background:#1e222c;border-radius:8px;padding:.6rem 1rem;margin:.8rem 0}pre{white-space:pre-wrap;margin:0;font:inherit}h3{margin:.2rem 0 .5rem;color:#a8b0c0}")
    return ("<!doctype html><html><head><meta charset='utf-8'>"
            "<meta http-equiv='Content-Security-Policy' content=\"default-src 'none'; style-src 'unsafe-inline'\">"
            f"<style>{css}</style></head><body><div class='b'>{html.escape(BANNER)}</div>"
            f"{'<ul>' + warns + '</ul>' if warns else ''}{''.join(parts) or '<p>(sin contenido de texto)</p>'}</body></html>")
