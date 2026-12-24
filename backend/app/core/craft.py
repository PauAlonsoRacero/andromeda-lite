"""craft.py — guía de calidad según lo que se pide crear. Los modelos pequeños producen plantillas en inglés, con imágenes rotas y sin cuidado;
estas reglas concretas (y la revisión automática de lint.py) son lo que más sube el resultado sin cambiar de modelo."""
from __future__ import annotations

import re

_WEB = re.compile(r"\b(html|css|p[aá]gina\s+web|web\b|sitio\s+web|landing|tienda\s+online|portfolio|portafolio|web\s*app|maqueta|index)\b", re.I)
_DOC = re.compile(r"\b(informe|documento|memoria|resumen|carta|curr[ií]culum|cv\b|presentaci[oó]n|an[aá]lisis)\b", re.I)
_CODE = re.compile(r"\b(script|programa|python|javascript|funci[oó]n|clase|api|c[oó]digo)\b", re.I)

WEB_GUIDE = """CALIDAD AL CREAR UNA PÁGINA WEB (síguelo al escribir el archivo):
- UN solo archivo HTML completo y terminado (con <style> y, si hace falta, <script> dentro), listo para abrir con doble clic. Nada de «aquí iría…» ni plantillas a medias.
- Todo el texto, nombres de productos, precios (en €) y <html lang> en el IDIOMA del usuario. Contenido realista y variado (mínimo 6 productos/secciones con nombres y descripciones distintos), no «Producto 1».
- SIN archivos externos que no existen: nada de <img src="foto.jpg">. Usa SVG inline, emojis grandes, degradados CSS o formas; si usas imágenes, que sean URLs que sepas que existen o generadas con CSS.
- Diseño cuidado: variables CSS (:root) con paleta coherente, tipografía del sistema (system-ui), espaciado generoso, tarjetas con sombra y radio, botones con :hover y :focus-visible, cabecera en flujo normal, nav visible con flex-wrap: wrap a 360px, hero con degradado, rejilla CSS grid responsive (auto-fit/minmax), @media para móvil, modo oscuro con prefers-color-scheme.
- Semántica y accesibilidad: <header>, <nav>, <main>, <section>, <footer>, alt/aria-label, contraste suficiente, <meta viewport>.
- Comprueba que cada propiedad interpolada exista en los datos y que los controles sigan visibles al estrechar la pantalla. No uses variables locales de otra función.
- Si es una tienda: escribe cada ficha directamente en HTML con precio en céntimos en data-price. Usa JS para añadir, quitar y recalcular total y contador desde un único estado. El carrito debe ser visible y operable en móvil.
- Usa <header id="inicio"> y <a href="#inicio"> para volver arriba. Cada enlace interno debe apuntar a un id existente. Para filtros usa button type="button" con data-filter, aria-pressed y hidden en las fichas. Define [hidden]{display:none!important}. No dependas de event global ni de servicios remotos. Evita acciones extra que no se han pedido.
- La navegación, el contenido y productos deben verse sin scripts ni red. Mejora progresivamente con JS. Nada de opacity:0 inicial, enlaces # vacíos, botones ficticios o clases que no existen. En móvil apila columnas y comprueba el menú. No inventes envíos, contactos ni verificaciones.
- Tras escribir, lee los avisos de calidad que devuelve write_file y corrígelos con edit_file antes de dar la tarea por terminada."""

DOC_GUIDE = """CALIDAD AL CREAR UN DOCUMENTO: estructura clara (título, secciones con subtítulos, listas solo cuando ayudan), contenido concreto y completo en el idioma del usuario, sin relleno ni frases genéricas, cifras y ejemplos reales; no dejes marcadores como [pendiente]."""

CODE_GUIDE = """CALIDAD AL CREAR CÓDIGO: archivo completo y ejecutable, con imports, manejo de errores razonable, nombres claros y un bloque de uso o `if __name__ == "__main__"` cuando aplique; sin pseudocódigo ni «…resto igual»."""


def user_texts(prompt: str | None, history: list | None = None, last: int = 2) -> str:
    """C3: texto con el que se decide la guía: SOLO lo que escribió el usuario (este mensaje y sus últimos `last` mensajes).
    Antes se miraba el prompt ya montado, con avisos del sistema, memoria, documentos y resultados web: el aviso «Búsqueda web»
    activaba la guía de páginas web en una pregunta de una línea (≈1.600 caracteres de más y un modelo pequeño que respondía
    con HTML)."""
    prev = [str(m.get("content") or "") for m in (history or []) if isinstance(m, dict) and m.get("role") == "user"][-last:]
    return " ".join([*prev, str(prompt or "")]).strip()


def guidance_for(*texts: str) -> str:
    """Guía de calidad para lo que el usuario está pidiendo (mira los últimos mensajes: «mejora el diseño» sigue hablando de la web)."""
    t = " ".join(x for x in texts if x)
    if _WEB.search(t):
        return WEB_GUIDE
    if _DOC.search(t):
        return DOC_GUIDE
    if _CODE.search(t):
        return CODE_GUIDE
    return ""


# ── B1: guía congelada por conversación (ANDROMEDA_FREEZE_CRAFT=1, apagado por defecto) ──────────────────────────────────────
_FROZEN: dict[str, str] = {}
_FROZEN_MAX = 256


def freeze_enabled() -> bool:
    import os
    return os.environ.get("ANDROMEDA_FREEZE_CRAFT", "").strip().lower() in ("1", "true", "yes", "on")


def forget_frozen(conv: str | None = None) -> None:
    if conv is None:
        _FROZEN.clear()
    else:
        _FROZEN.pop(conv, None)


def guidance_for_conv(conv: str, *texts: str) -> str:
    """Igual que `guidance_for`, pero con ANDROMEDA_FREEZE_CRAFT=1 la primera guía no vacía de la conversación se congela y se
    repite idéntica en los turnos siguientes (el texto de la capa no cambia → el prefijo de la caché KV se conserva). Antes de que
    exista una guía no vacía devuelve la normal. Sin id de conversación real («agent») no congela. Apagado = comportamiento previo."""
    g = guidance_for(*texts)
    if not freeze_enabled() or not conv or conv == "agent":
        return g
    if conv in _FROZEN:
        return _FROZEN[conv]
    if g:
        if len(_FROZEN) >= _FROZEN_MAX:
            _FROZEN.pop(next(iter(_FROZEN)))
        _FROZEN[conv] = g
    return g
