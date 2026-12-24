"""core/preview_csp.py — cabeceras de la vista previa (maestro 1.2 §11.1.B.3-4).

El contenido generado por el modelo es NO CONFIABLE. Para HTML, SVG y lo convertido a HTML (docx/xlsx/csv):
· por defecto SIN scripts: `sandbox` sin `allow-scripts`, `default-src 'none'` (nada de red, ni imágenes remotas, ni fuentes, ni iframes);
· con `?scripts=1` (el usuario pulsó «Permitir scripts» y vio el aviso): `allow-scripts` SIN `allow-same-origin`, y aun así
  `connect-src 'none'` + `form-action 'none'`: el script puede dibujar y calcular, pero NO puede sacar datos por la red ni enviar formularios.
Recursos relativos del propio proyecto (estilo.css, app.js, imágenes) sí se permiten (`'self'`).
"""
from __future__ import annotations

ACTIVE = {".html", ".htm", ".xhtml", ".svg"}
_DOCUMENTS = ACTIVE | {".svgz", ".xml", ".xsl", ".xslt", ".mhtml", ".mht", ".shtml"}

_BASE = ("default-src 'none'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; font-src 'self' data:; "
         "media-src 'self' data: blob:; form-action 'none'; base-uri 'none'; frame-ancestors 'self'")


def csp(scripts: bool = False) -> str:
    if scripts:
        # P29: sin allow-forms/allow-modals/allow-popups (form-action ya es 'none'); scripts sin red ni mismo origen
        return ("sandbox allow-scripts; " + _BASE + "; script-src 'self' 'unsafe-inline'; connect-src 'none'; worker-src 'none'")
    return "sandbox; " + _BASE


def headers(suffix: str, *, converted: bool = False, scripts: bool = False) -> dict:
    h = {"Cache-Control": "no-store, max-age=0", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer"}
    ext = suffix.lower()
    if converted or ext in _DOCUMENTS:
        h["Content-Security-Policy"] = csp(scripts and not converted and ext in ACTIVE)       # lo convertido (docx/xlsx/csv) nunca lleva scripts
    else:
        h["Content-Security-Policy"] = "sandbox allow-forms allow-modals"   # PDF, imágenes, texto: no ejecutan nada, pero el visor necesita no tener `default-src`
    return h


def mcp_app_csp() -> str:
    """NEW-05: interfaz de un servidor MCP. Scripts sí (es su función), pero origen opaco (sin `allow-same-origin`), sin
    red (`connect-src 'none'`) y sin subrecursos del propio Andromeda ('self' no aparece): solo `data:` e inline."""
    return ("sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
            "img-src data:; font-src data:; media-src data:; connect-src 'none'; worker-src 'none'; frame-src 'none'; "
            "form-action 'none'; base-uri 'none'; frame-ancestors 'self'")


def page_csp(nonce: str) -> str:
    """ART2-023: artefacto «página interactiva». Scripts SOLO con el nonce de esta respuesta; sin red (`connect-src 'none'`), sin subrecursos del
    propio Andromeda (no hay 'self'), sin formularios, ventanas, descargas ni navegación de la ventana superior (el `sandbox` no concede
    allow-same-origin, allow-top-navigation, allow-popups, allow-forms ni allow-downloads)."""
    if not nonce or not all(c.isalnum() or c in "-_" for c in nonce):
        raise ValueError("nonce no válido")
    return (f"sandbox allow-scripts; default-src 'none'; script-src 'nonce-{nonce}'; style-src 'unsafe-inline'; img-src data: blob:; font-src data:; "
            "media-src data: blob:; connect-src 'none'; worker-src 'none'; child-src 'none'; frame-src 'none'; object-src 'none'; manifest-src 'none'; "
            "form-action 'none'; base-uri 'none'; frame-ancestors 'self'")
