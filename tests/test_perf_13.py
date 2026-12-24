"""Rendimiento de animaciones (1.3): las animaciones INFINITAS solo pueden mover propiedades que el compositor resuelve
(transform, opacity, filter), para sostener 60-144 fps sin repintar. Las excepciones están enumeradas y justificadas."""
import re
from pathlib import Path

CSS = Path(__file__).resolve().parent.parent / "frontend" / "src" / "styles"
COMPOSITOR = {"transform", "opacity", "filter", "translate", "rotate", "scale", "clip-path"}
# Excepciones conocidas (pequeñas, de uso puntual): se listan para que una nueva no entre sin pensarlo.
# improve-shine: el texto del cuadro brilla solo mientras se mejora el mensaje.
# ui7-shimmer es el mismo brillo de texto que thinkShimmer (una línea, solo mientras el paso está en curso).
EXCEPCIONES = {"breathe", "skeletonSweep", "thinkShimmer", "ui7-shimmer", "improve-shine"}


def _css():
    return "\n".join(p.read_text(encoding="utf-8") for p in sorted(CSS.glob("*.css")))


def _keyframes(css):
    out = {}
    for m in re.finditer(r"@keyframes\s+([\w-]+)\s*\{", css):
        i, d = m.end(), 1
        while d and i < len(css):
            d += (css[i] == "{") - (css[i] == "}")
            i += 1
        out[m.group(1)] = set(re.findall(r"([a-z-]+)\s*:", css[m.end():i]))
    return out


def test_las_animaciones_infinitas_solo_usan_propiedades_del_compositor():
    css = _css()
    kf = _keyframes(css)
    usadas = set()
    for m in re.finditer(r"animation\s*:([^;}]+)", css):
        decl = m.group(1)
        if "infinite" not in decl:
            continue
        for part in decl.split(","):
            if "infinite" in part:
                usadas.update(n for n in re.findall(r"[A-Za-z][\w-]*", part) if n in kf)
    assert usadas, "no se detectó ninguna animación infinita"
    malas = {n: sorted(kf[n] - COMPOSITOR) for n in usadas if n not in EXCEPCIONES and kf[n] - COMPOSITOR}
    assert not malas, f"animaciones infinitas que repintan: {malas}"


def test_ningun_fondo_usa_blur():
    """Ni focos, bandas, olas ni los extra: el desenfoque va horneado en degradados (blur sobre capas enormes hundía el fps y el
    contenedor lo recortaba en bordes duros)."""
    css = _css()
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    for m in re.finditer(r"([^{}]*\.(?:bg-orb|bg-band|bg-wave|bgx)[^{}]*)\{([^}]*)\}", css):
        assert "blur(" not in m.group(2), m.group(1).strip()


def test_la_transmutacion_existe_y_respeta_reducir_movimiento():
    css = (CSS / "liquid.css").read_text(encoding="utf-8")
    assert "html.transmuting" in css and "view-transition" not in css  # el blur no puede parpadear
    js = (CSS.parent / "services" / "transmute.js").read_text(encoding="utf-8")
    assert "prefers-reduced-motion" in js


def test_el_fondo_no_anima_filtros_en_css():
    """UI2: el fondo es un lienzo WebGL2 (Andromeda Field). Su CSS no anima filter:blur sobre capas enormes (hundía el fps)."""
    css = (CSS / "andromeda2.css").read_text(encoding="utf-8")
    for sel in (".a2-static", ".a2-field"):
        for m in re.finditer(r"^" + re.escape(sel) + r"[^{,]*\{[^}]*\}", css, re.M):
            assert "blur(" not in m.group(0), sel


def test_el_fondo_usa_la_paleta_y_no_colores_fijos():
    """UI2: los tonos del fondo salen del tema (o de los colores propios); el shader recibe paradas, no colores escritos."""
    app = (CSS.parent / "App.jsx").read_text(encoding="utf-8")
    assert "huesFromTheme(" in app and "hues={bgHues}" in app
    field = (CSS.parent / "services" / "field.js").read_text(encoding="utf-8")
    frag = field[field.index("export const FRAG"):]
    assert "uniform vec3 uStops[5]" in frag and not re.search(r"#[0-9a-fA-F]{6}", frag)
