"""design_system_guard.py — `DESIGN.md` de un proyecto: escribirlo, leerlo, proponer tres direcciones y comprobar que lo entregado lo cumple.

`DESIGN.md` es texto para personas. Solo se leen de él las líneas `- papel: valor` de sus apartados Colores y Letra; el resto son reglas en
prosa que se dan al modelo. Un color cumple la guía si es uno de los suyos o una mezcla de uno de ellos con sus neutros (los fondos suaves, los
bordes y las portadas se calculan así). Lo que no cumple se cambia por el color de la guía más parecido que se siga leyendo igual de bien.
Sin modelo y sin red. Las reglas generales de todos los entornos siguen en `config/design_systems/DESIGN.md`."""
from __future__ import annotations

import copy
import re
from collections.abc import Iterator
from dataclasses import dataclass

from app.environments import design_system as D
from app.environments.color import contrast, hex6, mix, rgb

MAX_TEXT = 20_000
MAX_NOTES = 2_000
ROLES = ("primary", "accent", "background", "text", "surface", "muted")
FONT_ROLES = ("heading", "body")
# Cómo se llama cada papel en el archivo, en los seis idiomas de la app. El primero es el que se escribe.
_NOMBRES = {"primary": "principal|primario|primary|primari|primär|principale|主色", "accent": "acento|accent|akzent|强调色", "background": "fondo|background|fons|hintergrund|fond|背景",
            "text": "texto|text|texte|文字", "surface": "superficie|surface|superfície|fläche|卡片", "muted": "secundario|muted|secundari|gedämpft|atténué|次要文字",
            "heading": "títulos|titulos|headings?|títols|überschriften|titres|标题", "body": "cuerpo|body|cos|fließtext|corps|正文"}
_LINEA = re.compile(r"^\s*[-*]\s+\**([^:*`]{2,40}?)\**\s*:\**\s*(.+?)\s*$")
_HEX = re.compile(r"#[0-9a-fA-F]{6}\b|#[0-9a-fA-F]{3}\b")
_TEMA = re.compile(r"^\s*(?:tema(?: base)?|base theme|theme)\s*:\s*`?([a-z_]+)`?\s*$", re.I | re.M)


class GuideError(ValueError):
    pass


@dataclass(frozen=True)
class Guide:
    style: D.Style
    notes: str = ""

    @property
    def palette(self) -> dict[str, str]:
        return {**{k: self.style.colors[k] for k in ROLES}, **{f"chart-{i}": self.style.colors[f"chart-{i}"] for i in range(1, 7)}}


# ── el archivo ────────────────────────────────────────────────────────────────────────────────
def render(st: D.Style, *, name: str = "", notes: str = "") -> str:
    """El `DESIGN.md` de un estilo, listo para que una persona lo cambie a mano."""
    papel = lambda k: _NOMBRES[k].split("|", 1)[0].capitalize()                      # noqa: E731
    uso = {"primary": "titulares, barras y lo que hay que ver primero", "accent": "un detalle por vista", "background": "fondo de página", "text": "texto normal",
           "surface": "tarjetas y filas", "muted": "notas, ejes y pies"}
    return "\n".join([f"# Guía de diseño{': ' + ' '.join(name.split()) if name.strip() else ''}", "", f"Tema base: `{st.theme}`", "", "## Colores", "",
                      *(f"- {papel(k)}: `{st.colors[k]}` ({uso[k]})" for k in ROLES), "", "## Letra", "",
                      *(f"- {papel(k)}: {st.fonts[k][0]}" for k in FONT_ROLES), "", "## Reglas", "",
                      notes.strip() or "- El color sale siempre de esta lista.\n- Un solo elemento dominante por vista.", ""])


def parse(text: str) -> Guide:
    """Lee un `DESIGN.md`, también si lo ha retocado una persona. GuideError con el motivo si no se puede usar."""
    if not isinstance(text, str) or not text.strip():
        raise GuideError("la guía está vacía")
    if len(text) > MAX_TEXT:
        raise GuideError(f"la guía pasa de {MAX_TEXT} caracteres")
    m = _TEMA.search(text)
    if m and m[1].lower() not in D.THEME_IDS:
        raise GuideError(f"tema base desconocido «{m[1][:40]}»")
    colores, letras, resto = {}, {}, []
    for ln in text.splitlines():
        g = _LINEA.match(ln)
        papel = next((k for k, p in _NOMBRES.items() if g and re.fullmatch(p, g[1].strip(), re.I)), None)
        if papel in ROLES and papel not in colores and ("#" in g[2] or "`" in g[2]):
            h = _HEX.search(g[2])
            if not h:
                raise GuideError(f"«{g[1].strip()}»: el color se escribe como #rrggbb")
            colores[papel] = hex6(h[0])
        elif papel in FONT_ROLES and papel not in letras and (f := next((f for f in D.FONTS if re.search(rf"\b{f}\b", g[2], re.I)), None)):
            letras[papel] = f
        else:
            resto.append(ln)
    if not colores and not m:
        raise GuideError("no encuentro ningún color: escribe líneas como «- Principal: #1f4e79»")
    base = D.resolve(m[1].lower() if m else None)
    st = D.overlay(base, {k: v for k, v in colores.items() if v != base.colors[k]}, letras)          # lo que no cambia no obliga a recalcular bordes y superficies
    if contrast(st.colors["text"], st.colors["background"]) < D.AA:
        raise GuideError(f"el texto no se lee sobre el fondo ({contrast(st.colors['text'], st.colors['background']):.1f}:1, mínimo {D.AA}:1)")
    return Guide(st, _reglas("\n".join(resto)))


def _reglas(text: str) -> str:
    """Lo escrito para personas: sin títulos, sin las líneas de tokens y con tope."""
    ls = [x.strip() for x in text.splitlines() if x.strip() and not x.lstrip().startswith("#") and not _TEMA.match(x)]
    return "\n".join(ls)[:MAX_NOTES]


def retoken(text: str, colors: dict[str, str], fonts: dict[str, str] | None = None) -> str:
    """Cambia los valores de la guía sin tocar lo demás: lo que la persona escribió se queda."""
    out = []
    for ln in text.splitlines():
        g = _LINEA.match(ln)
        papel = next((k for k, p in _NOMBRES.items() if g and re.fullmatch(p, g[1].strip(), re.I)), None)
        if papel in colors and hex6(colors[papel]) and _HEX.search(ln):
            ln = _HEX.sub(hex6(colors[papel]), ln, count=1)
        elif fonts and papel in fonts and fonts[papel] in D.FONTS:
            ln = re.sub("|".join(rf"\b{f}\b" for f in D.FONTS), fonts[papel], ln, count=1, flags=re.I)
        out.append(ln)
    return "\n".join(out) + ("\n" if text.endswith("\n") else "")


def prompt(g: Guide) -> str:
    """Lo que ve el modelo: los valores y las reglas, como datos de la persona."""
    p = "; ".join(f"{k} {v}" for k, v in list(g.palette.items())[:6])
    return f"Guía de diseño del proyecto. Colores permitidos: {p}. Letra: {g.style.fonts['heading'][0]} en títulos y {g.style.fonts['body'][0]} en el cuerpo." + (f"\n{g.notes}" if g.notes else "")


# ── tres direcciones ──────────────────────────────────────────────────────────────────────────
_CARACTER = {                                                                          # con qué encargos va cada tema; sin coincidencias, el orden de siempre
    "executive_dark": r"inversor\w*|investor\w*|consejo|board|direcci[óo]n|ejecutiv\w*|executive|pitch|premium|lujo|luxury|vorstand|direction",
    "swiss_minimal": r"producto|product\w*|minimal\w*|limpi\w*|clean|diseñ\w*|design\w*|empresa|company|unternehmen",
    "tech_slate": r"t[ée]cnic\w*|tech\w*|software|api|datos|data|cloud|nube|seguridad|security|\bia\b|\bai\b|mlops|devops|sistema\w*|kubernetes",
    "academic_serif": r"tesis|thesis|paper|investigaci[óo]n|research|universi\w*|clase|curso|course|estudio|study|escuela|school",
    "ocean_brief": r"finan\w*|banco|bank\w*|consultor\w*|consult\w*|informe|report|estrateg\w*|strateg\w*|salud|health\w*|trimest\w*",
    "forest_growth": r"energ\w*|sosteni\w*|sustain\w*|clima\w*|climate|verde|green|natur\w*|agr\w*|medio ambiente|reciclaj\w*",
    "aubergine_studio": r"marca|brand\w*|creativ\w*|cultur\w*|moda|fashion|evento|event\w*|arte?|campañ\w*|campaign",
    "signal_ink": r"lanzamiento|launch\w*|urgente|noticia\w*|news|deporte\w*|sport\w*|startup|marketing|venta\w*|sales",
    "editorial_paper": r"historia|story|revista|magazine|libro|book|viaje\w*|travel|gastron\w*|receta\w*|entrevista\w*|memoria"}


def _lejos(a: D.Style, b: D.Style) -> float:
    """Cuánto se distinguen dos estilos a primera vista: fondo, color principal y tipo de letra."""
    d = lambda x, y: sum((p - q) ** 2 for p, q in zip(rgb(x), rgb(y), strict=True)) ** 0.5                     # noqa: E731
    return d(a.colors["background"], b.colors["background"]) + d(a.colors["primary"], b.colors["primary"]) + 120 * (a.fonts["heading"][1] != b.fonts["heading"][1])


def directions(ask: str = "", current: D.Style | None = None, n: int = 3) -> list[D.Style]:
    """`n` estilos distintos entre sí: el que mejor va con el encargo y los más alejados de él. El que ya tiene el proyecto no se repite."""
    puntos = {t: len(re.findall(rf"(?<!\w)(?:{p})(?!\w)", ask, re.I)) for t, p in _CARACTER.items()}
    libres = [D.resolve(t) for t in sorted(D.THEME_IDS, key=lambda t: (-puntos.get(t, 0), D.THEME_IDS.index(t))) if not current or t != current.theme]
    elegidos = [libres.pop(0)]
    while libres and len(elegidos) < n:
        mejor = max(libres, key=lambda s: min(_lejos(s, e) for e in elegidos) + 60 * puntos.get(s.theme, 0))
        libres.remove(mejor)
        elegidos.append(mejor)
    return elegidos


# ── comprobar y corregir ──────────────────────────────────────────────────────────────────────
_CERCA = 14.0                                                                          # distancia RGB que no se distingue a simple vista


def _dist(p, q) -> float:
    return sum((a - b) ** 2 for a, b in zip(p, q, strict=True)) ** 0.5


def _al_tramo(p, a, b) -> float:
    """Distancia de `p` a cualquier mezcla de `a` y `b`."""
    ab = [y - x for x, y in zip(a, b, strict=True)]
    n = sum(v * v for v in ab)
    t = max(0.0, min(1.0, sum((q - x) * v for q, x, v in zip(p, a, ab, strict=True)) / n)) if n else 0.0
    return _dist(p, [x + t * v for x, v in zip(a, ab, strict=True)])


def allowed(color: str, st: D.Style) -> bool:
    """¿Es un color de la guía, o una mezcla de uno de ellos con sus neutros?"""
    p, c = rgb(color), st.colors
    neutros = [rgb(c[k]) for k in ("background", "text", "surface", "on-primary")]
    return any(_al_tramo(p, rgb(v), q) <= _CERCA for v in c.values() for q in neutros)


def nearest(color: str, st: D.Style, *, on: str | None = None) -> str:
    """El color de la guía más parecido. Con `on` (el fondo que tiene detrás) no se pierde lectura: si antes se leía, después también."""
    p = rgb(color)
    cand = [st.colors[k] for k in ("primary", "accent", "text", "muted", "surface", "background", "positive", "warning", "negative", *(f"chart-{i}" for i in range(1, 7)))]
    if not on:                                                                         # un fondo suave pasa a otro fondo suave, no a un color pleno
        cand += [mix(st.colors[k], st.colors["background"], t) for k in ("primary", "accent", *(f"chart-{i}" for i in range(1, 7))) for t in (0.4, 0.8)]
    if on:
        pide = min(D.AA, contrast(color, on))
        cand = [c for c in cand if contrast(c, on) >= pide] or [max(cand, key=lambda c: contrast(c, on))]
    return min(cand, key=lambda c: _tono(p, rgb(c)))


def _tono(a, b) -> float:
    """Parecido a la vista: la distancia ponderada de siempre (rojo medio), que respeta el tono mejor que la euclídea."""
    r = (a[0] + b[0]) / 2
    dr, dg, db = (x - y for x, y in zip(a, b, strict=True))
    return ((2 + r / 256) * dr * dr + 4 * dg * dg + (2 + (255 - r) / 256) * db * db) ** 0.5


_CLAVES = {"color", "fill", "stroke", "background", "textColor", "lineColor", "borderColor"}
_PROPS = r"color|background(?:-color)?|border(?:-(?:top|right|bottom|left))?(?:-color)?|fill|stroke|outline(?:-color)?|stop-color|box-shadow|text-decoration-color"
_CSS = re.compile(rf"((?:^|[;{{\"'\s])(?:{_PROPS})\s*[:=]\s*[\"']?)([^;}}\"'<>]*)", re.I)
_RAIZ = re.compile(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{3,6})\b", re.I)


def _visit(v, path: str, fondo: str) -> Iterator[tuple[dict, str, str, str]]:
    """Cada color suelto de un contenido con capas: (objeto, clave, ruta, fondo que tiene detrás si es letra)."""
    if isinstance(v, dict):
        nota = "nodes" in path                                                          # en la pizarra «color» es el papel de la nota
        fondo = hex6(v.get("background")) or fondo
        for k, x in v.items():
            if k in ("theme", "tokens", "source", "src", "image"):
                continue
            if k in _CLAVES and hex6(x):
                yield v, k, f"{path}/{k}", "" if nota or k not in ("color", "textColor") else fondo
            elif isinstance(x, (dict, list)):
                yield from _visit(x, f"{path}/{k}", fondo)
    elif isinstance(v, list):
        for i, x in enumerate(v):
            yield from _visit(x, f"{path}/{i}", fondo)


def check(kind: str, content: dict, g: Guide) -> list[dict]:
    """Qué no sigue la guía: [{where, kind: color|raw|font|theme, found, use}]. Vacía = cumple."""
    st, out = g.style, []
    if kind == "page":
        html = str(content.get("html") or "")
        _corrige_css(html, st, out)
        return out[:200]
    th = content.get("theme")
    if isinstance(th, dict) and th.get("system"):
        quiere = D.to_content(st)
        out += [{"where": f"/theme/{k}", "kind": "font" if k.startswith("font") else "theme", "found": str(th.get(k) or ""), "use": v}
                for k, v in quiere.items() if k != "system" and str(th.get(k) or "").lower() != v.lower()]
    for obj, k, ruta, fondo in _visit(content, "", st.colors["background"]):
        c = hex6(obj[k])
        if not allowed(c, st):
            out.append({"where": ruta, "kind": "color", "found": c, "use": nearest(c, st, on=fondo or None)})
    return out[:200]


def fix(kind: str, content: dict, g: Guide) -> tuple[dict, int]:
    """El contenido con todo dentro de la guía y cuántas cosas ha cambiado. No toca textos, medidas ni datos."""
    hallado = check(kind, content, g)
    if not hallado:
        return content, 0
    if kind == "page":
        nuevo = _corrige_css(str(content.get("html") or ""), g.style, [])
        return {**content, "html": nuevo}, len(hallado)
    c = copy.deepcopy(content)
    if any(h["where"].startswith("/theme/") for h in hallado):
        c["theme"] = {**c["theme"], **D.to_content(g.style)}
    for obj, k, _, fondo in list(_visit(c, "", g.style.colors["background"])):
        if not allowed(hex6(obj[k]), g.style):
            obj[k] = nearest(hex6(obj[k]), g.style, on=fondo or None)
    return c, len(hallado)


def _corrige_css(html: str, st: D.Style, out: list[dict]) -> str:
    """Una página: las variables de :root toman el valor de la guía y los colores sueltos pasan a usar la variable. Apunta en `out` lo que encuentra."""
    tokens = {k: v for k, v in D.css_tokens(st).items() if v.startswith("#")}

    def raiz(m: re.Match) -> str:
        k, v = m[1].lower(), hex6(m[2])
        if v is None:
            return m[0]
        bien = tokens.get(k) or (v if allowed(v, st) else nearest(v, st))
        if bien != v:
            out.append({"where": k, "kind": "theme" if k in tokens else "color", "found": v, "use": bien})
        return f"{m[1]}:{bien}" if bien != v else m[0]
    html = _RAIZ.sub(raiz, html)
    con_var = {v: k for k, v in reversed([(k.lower(), hex6(v)) for k, v in _RAIZ.findall(html)])}

    def suelto(m: re.Match) -> str:
        atributo = "=" in m[1]                                                          # fill="…" de un SVG no admite var()

        def uno(h: re.Match) -> str:
            v = hex6(h[0])
            bien = v if allowed(v, st) else nearest(v, st)
            usa = f"var({con_var[bien]})" if bien in con_var and not atributo else bien
            if usa != v:
                out.append({"where": m[1].strip(" ;{\"':="), "kind": "color" if bien != v else "raw", "found": v, "use": usa})
                return usa
            return h[0]
        return m[1] + _HEX.sub(uno, m[2])
    return re.sub(r"(<style\b[^>]*>)(.*?)(</style>)|<(?!/|script|style)[a-z][^>]*>", lambda t: t[1] + _CSS.sub(suelto, t[2]) + t[3] if t[1] else _CSS.sub(suelto, t[0]), html, flags=re.I | re.S)


def tints(st: D.Style) -> list[str]:
    """Los colores que ofrece la barra de diseño además de los de la guía: versiones suaves de los dos principales."""
    return [mix(st.colors[k], st.colors["background"], t) for k in ("primary", "accent") for t in (0.35, 0.8)]
