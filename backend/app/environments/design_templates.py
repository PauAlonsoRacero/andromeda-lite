"""design_templates.py — cinco composiciones de partida, una por formato de publicación, dibujadas con el estilo elegido.

Son capas normales: todo se mueve y se edita. El texto se ajusta a su hueco (`_Canvas.text`), así que un título largo no se sale."""
from __future__ import annotations

from app.environments import scene
from app.environments.color import contrast, mix
from app.environments.design_system import Style
from app.environments.layers import PRESETS, svg_from_board

EXAMPLES = {
    "ig_post": {"kicker": "Nuevo", "title": "Tres ideas para empezar el lunes con ventaja", "subtitle": "Guárdalo y pruébalas esta semana.", "cta": "Leer más", "icon": "bolt"},
    "ig_story": {"kicker": "Solo hoy", "title": "Abrimos las plazas del taller", "subtitle": "Dos horas, doce personas, un proyecto terminado.", "cta": "Reserva tu sitio", "icon": "calendar"},
    "linkedin_card": {"kicker": "Informe", "title": "Lo que aprendimos en doce meses", "subtitle": "Cuatro decisiones que cambiaron el resultado.", "cta": "", "icon": "chart"},
    "youtube_thumb": {"kicker": "Guía", "title": "Hazlo en 10 minutos", "subtitle": "", "cta": "", "icon": "play"},
    "poster_a4": {"kicker": "Encuentro", "title": "Noche de ciencia abierta", "subtitle": "Charlas cortas, demostraciones y preguntas sin guion.", "when": "Viernes 14 de marzo, 19:00", "where": "Centro cívico, sala grande", "cta": "Entrada libre", "icon": "star"},
}
FIELDS = {"kicker": 30, "title": 120, "subtitle": 200, "cta": 40, "when": 60, "where": 80, "icon": 20}


def _strip(st: Style) -> tuple[str, str]:
    """(fondo del bloque de color, tinta encima) con contraste suficiente."""
    return st.colors["primary"], st.colors["on-primary"]


def _badge(c, x: float, y: float, text: str, *, inverso: bool = False) -> float:
    """Etiqueta del ancho de su texto. Devuelve lo que ocupa hacia abajo."""
    if not text:
        return 0
    s = 22 * c.k
    fondo, tinta = _strip(c.st)
    fondo, tinta = (tinta, fondo) if inverso else (fondo, tinta)
    w, h = (len(text) * 0.62 + 1.8) * s, s * 1.9
    c.layers.append({"id": c._id("etiqueta"), "type": "badge", "name": "Etiqueta", "x": round(x, 1), "y": round(y, 1), "w": round(w, 1), "h": round(h, 1), "text": text, "fontSize": round(s, 1),
                     "fill": fondo, "color": tinta, "font": scene.CLASS[c.st.fonts["body"][1]]})
    return h + 28 * c.k


def _icon(c, name: str, x: float, y: float, s: float, color: str, grosor: float | None = None) -> None:
    c.layers.append({"id": c._id("icono"), "type": "icon", "name": "Icono", "icon": name, "x": round(x, 1), "y": round(y, 1), "w": round(s, 1), "h": round(s, 1), "color": color, **({"strokeWidth": round(grosor, 1)} if grosor else {})})


def _ink(c, *ids: int, color: str) -> None:
    for i in ids:
        c.layers[i]["color"] = color


def _ig_post(c, d: dict) -> None:
    fondo, tinta = _strip(c.st)
    alto = c.h * 0.3
    c.rect("bloque", 0, 0, c.w, alto, fondo)
    s = alto * 0.5
    _icon(c, d["icon"], c.m, (alto - s) / 2, s, tinta)
    y = alto + c.h * 0.06
    y += _badge(c, c.m, y, d["kicker"])
    _, a = c.text("titulo", c.m, y, c.w - 2 * c.m, c.h * 0.36, d["title"], 78, small=36, role="heading", bold=True, lines=5)
    c.text("subtitulo", c.m, y + a + 24 * c.k, c.w - 2 * c.m, c.h * 0.12, d["subtitle"], 32, small=22, color="muted", lines=3)
    if d["cta"]:
        c.line("filete", c.m, c.h - c.m - 44 * c.k, c.w - c.m, c.h - c.m - 44 * c.k, c.st.colors["border"], 2 * c.k)
        c.text("llamada", c.m, c.h - c.m - 30 * c.k, c.w - 2 * c.m - 60 * c.k, 40 * c.k, d["cta"], 26, small=20, color="primary", bold=True, lines=1)
        _icon(c, "arrow", c.w - c.m - 36 * c.k, c.h - c.m - 28 * c.k, 36 * c.k, c.st.colors["primary"])


def _ig_story(c, d: dict) -> None:
    fondo, tinta = _strip(c.st)
    c.scene.board["background"] = fondo
    seguro = c.h * 0.14                                                   # arriba y abajo la app pone sus botones
    w = c.w - 2 * c.m
    _icon(c, d["icon"], c.m, seguro, 150 * c.k, tinta)
    y = seguro + 210 * c.k
    y += _badge(c, c.m, y, d["kicker"], inverso=True)
    n = len(c.layers)
    _, a = c.text("titulo", c.m, y, w, c.h * 0.34, d["title"], 96, small=44, role="heading", bold=True, lines=6)
    c.text("subtitulo", c.m, y + a + 28 * c.k, w, c.h * 0.14, d["subtitle"], 34, small=24, lines=4)
    suave = mix(tinta, fondo, 0.12)
    for i, ly in enumerate(c.layers[n:]):
        ly["color"] = tinta if i == 0 or contrast(suave, fondo) < 4.5 else suave
    if d["cta"]:
        h = 92 * c.k
        c.rect("boton", c.m, c.h - seguro - h, w, h, tinta, radius=min(h / 2, c.st.radius * 2 * c.k))
        c.text("llamada", c.m, c.h - seguro - h * 0.68, w, h * 0.5, d["cta"], 32, small=22, bold=True, align="center", lines=1)
        c.layers[-1]["color"] = fondo


def _linkedin(c, d: dict) -> None:
    fondo, tinta = _strip(c.st)
    x = c.w * 0.68
    c.rect("bloque", x, 0, c.w - x, c.h, fondo)
    s = (c.w - x) * 0.5
    _icon(c, d["icon"], x + (c.w - x - s) / 2, (c.h - s) / 2, s, tinta)
    y = c.h * 0.16
    y += _badge(c, c.m, y, d["kicker"])
    _, a = c.text("titulo", c.m, y, x - 2 * c.m, c.h * 0.42, d["title"], 96, small=34, role="heading", bold=True, lines=4)
    c.text("subtitulo", c.m, y + a + 20 * c.k, x - 2 * c.m, c.h * 0.2, d["subtitle"], 34, small=20, color="muted", lines=3)


def _youtube(c, d: dict) -> None:
    """Se ve del tamaño de un sello: pocas palabras, enormes, y nada en la esquina de abajo a la derecha, donde va la duración."""
    fondo, tinta = _strip(c.st)
    c.scene.board["background"] = fondo
    lado = c.h * 0.42
    c.layers.append({"id": c._id("disco"), "type": "ellipse", "name": "Disco", "x": round(c.w - lado - c.m, 1), "y": round(c.m, 1), "w": round(lado, 1), "h": round(lado, 1), "fill": tinta})
    _icon(c, d["icon"], c.w - c.m - lado * 0.7, c.m + lado * 0.25, lado * 0.5, fondo, lado * 0.06)
    y = c.m + _badge(c, c.m, c.m, d["kicker"], inverso=True)
    c.text("titulo", c.m, max(y, c.h * 0.3), c.w - 3 * c.m - lado, c.h * 0.62, d["title"], 150, small=60, role="heading", bold=True, lines=3)
    _ink(c, -1, color=tinta)


def _poster(c, d: dict) -> None:
    fondo, tinta = _strip(c.st)
    w = c.w - 2 * c.m
    y = c.m
    y += _badge(c, c.m, y, d["kicker"])
    _, a = c.text("titulo", c.m, y + 10 * c.k, w, c.h * 0.36, d["title"], 104, small=48, role="heading", bold=True, lines=5)
    c.text("subtitulo", c.m, y + a + 34 * c.k, w * 0.86, c.h * 0.12, d["subtitle"], 28, small=20, color="muted", lines=4)
    alto = c.h * 0.3
    c.rect("bloque", 0, c.h - alto, c.w, alto, fondo)
    yy = c.h - alto + c.m * 0.9
    for icono, txt in (("clock", d["when"]), ("pin", d["where"])):
        if txt:
            _icon(c, icono, c.m, yy, 40 * c.k, tinta)
            c.text("dato", c.m + 62 * c.k, yy + 2 * c.k, w - 62 * c.k, 44 * c.k, txt, 28, small=18, bold=True, lines=1)
            _ink(c, -1, color=tinta)
            yy += 66 * c.k
    if d["cta"]:
        c.text("llamada", c.m, c.h - c.m * 0.6 - 60 * c.k, w * 0.7, 60 * c.k, d["cta"], 40, small=24, role="heading", bold=True, lines=1)
        _ink(c, -1, color=tinta)
    _icon(c, d["icon"], c.w - c.m - 130 * c.k, c.h - c.m * 0.7 - 130 * c.k, 130 * c.k, tinta)


_DRAW = {"ig_post": _ig_post, "ig_story": _ig_story, "linkedin_card": _linkedin, "youtube_thumb": _youtube, "poster_a4": _poster}


def template(preset: str, st: Style, content: dict | None = None, *, id: str = "a1") -> dict:
    """Artboard con capas para un formato. Los huecos que no se dan van con su texto de ejemplo; un hueco con «» queda vacío."""
    from app.environments.layers import ICONS
    if preset not in _DRAW:
        raise ValueError(f"formato desconocido «{str(preset)[:40]}» (hay: {', '.join(_DRAW)})")
    extra = set(content or {}) - set(FIELDS)
    if extra:
        raise ValueError(f"campos desconocidos: {', '.join(sorted(map(str, extra)))[:120]}")
    d = {k: "" for k in FIELDS} | EXAMPLES[preset] | {k: " ".join(str(v or "").split())[:FIELDS[k]] for k, v in (content or {}).items()}
    if d["icon"] not in ICONS:
        d["icon"] = EXAMPLES[preset]["icon"]
    c = scene._Canvas(st, *PRESETS[preset])                                # noqa: SLF001 — mismo paquete
    _DRAW[preset](c, d)
    b = {**c.scene.board, "id": id, "name": (d["title"] or preset)[:60], "layers": c.layers}
    b["source"] = svg_from_board(b)
    return b
