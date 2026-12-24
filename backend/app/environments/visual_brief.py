"""visual_brief.py — de «una foto para la portada» a un encargo que un modelo de imagen entiende: sujeto, escena, luz, encuadre, paleta y formato.

Los modelos de imagen ignoran las negaciones («sin texto» suele añadir texto): lo que no se quiere se dice en positivo. La paleta es la de la
marca, con nombres de color además de su código, y el tamaño sale exacto para el hueco en el que va la imagen."""
from __future__ import annotations

import colorsys
import re

SHOTS = {"photo": ("editorial photograph", "35mm lens, eye level, shallow depth of field", "soft natural window light"),
         "product": ("studio product photograph", "85mm lens, slightly above eye level", "large softbox key light with gentle fill"),
         "people": ("documentary photograph", "50mm lens, candid framing, subject off-centre", "warm late-afternoon light"),
         "abstract": ("abstract geometric illustration", "flat frontal composition, generous empty areas", "even, shadowless light"),
         "illustration": ("clean vector illustration", "isometric view, simple shapes", "even light, long soft shadows"),
         "aerial": ("aerial photograph", "wide-angle drone view from above", "early-morning side light")}
_TIPO = (("aerial", r"a[ée]re[ao]|dron|aerial|vista de p[áa]jaro"), ("product", r"producto|product|bodeg[óo]n|envase|packaging"), ("people", r"persona|gente|equipo|people|team|retrat|portrait|cliente"),
         ("abstract", r"abstract|textura|fondo|background|geom[ée]tric"), ("illustration", r"ilustraci|illustration|dibuj|vector|isom[ée]tric"))
# Lo que se pide evitar, dicho como lo que SÍ se quiere.
_POSITIVO = ((r"\b(?:sin|no|without)\s+(?:text\w*|letras?|words?|logos?)\b", "clean unmarked surfaces"), (r"\b(?:sin|no|without)\s+(?:gente|personas?|people)\b", "an empty, quiet place"),
             (r"\b(?:sin|no|without)\s+(?:ruido|desorden|clutter)\b", "a tidy, uncluttered scene"), (r"\b(?:sin|no|without)\s+(?:sombras?|shadows?)\b", "even, shadowless light"))
MULT = 64                                                                       # los modelos de difusión piden lados múltiplos de 64


def color_name(h: str) -> str:
    r, g, b = (int(h[i:i + 2], 16) / 255 for i in (1, 3, 5))
    t, luz, s = colorsys.rgb_to_hls(r, g, b)
    if s < 0.12:
        return "white" if luz > 0.93 else "light grey" if luz > 0.7 else "grey" if luz > 0.3 else "near-black"
    base = next(n for lim, n in ((15, "red"), (45, "orange"), (68, "yellow"), (165, "green"), (200, "teal"), (255, "blue"), (290, "violet"), (335, "magenta"), (361, "red")) if t * 360 < lim)
    return ("pale " if luz > 0.78 else "deep " if luz < 0.32 else "") + base


def size_for(ratio: float, *, long_side: int = 1024) -> tuple[int, int]:
    """(ancho, alto) múltiplos de 64 con la proporción pedida y el lado largo en `long_side`."""
    if not 0.2 <= ratio <= 5:
        raise ValueError("proporción fuera de rango")
    w, h = (long_side, long_side / ratio) if ratio >= 1 else (long_side * ratio, long_side)
    r = lambda v: max(MULT * 4, round(v / MULT) * MULT)                          # noqa: E731
    return r(w), r(h)


def compile_brief(intent: str, *, style=None, ratio: float = 16 / 9, shot: str | None = None, space: str = "", long_side: int = 1024) -> dict:
    """{prompt, width, height, shot}. `style`: la marca o el tema (Style); `space`: dónde irá texto encima (left | right | top | bottom)."""
    asunto = " ".join(str(intent or "").split())
    extra = []
    for rx, pos in _POSITIVO:
        asunto, n = re.subn(rx + r"[,.;]?", "", asunto, flags=re.I)
        if n:
            extra.append(pos)
    asunto = re.sub(r"\s{2,}", " ", asunto).strip(" ,.;")
    if not asunto:
        raise ValueError("di qué tiene que verse en la imagen")
    shot = shot if shot in SHOTS else next((k for k, rx in _TIPO if re.search(rx, asunto, re.I)), "photo")
    medio, camara, luz = SHOTS[shot]
    partes = [f"{medio[0].upper()}{medio[1:]}: {asunto}", camara, luz]
    if style is not None:
        cs = [style.colors[k] for k in ("primary", "accent", "surface")]
        partes.append("colour palette built around " + ", ".join(f"{color_name(c)} ({c})" for c in cs))
    if space in ("left", "right", "top", "bottom"):
        partes.append(f"calm empty area on the {space} for a headline")
    partes += extra or ["clean unmarked surfaces"]
    w, h = size_for(ratio, long_side=long_side)
    return {"prompt": ". ".join(partes) + ".", "width": w, "height": h, "shot": shot}


class VisualBriefCompiler:
    """La misma función, con el estilo ya puesto."""

    def __init__(self, style=None):
        self.style = style

    def compile(self, intent: str, **kw) -> dict:
        return compile_brief(intent, style=self.style, **kw)
