"""consolidate.py — la memoria no puede contradecirse: «prefiero hablar en inglés» y, después, «prefiero que me hables en castellano»
NO conviven; la más reciente sustituye a la anterior. También detecta la negación («prefiero NO hablar en inglés»), que antes se tomaba
por un duplicado de la frase afirmativa (comparten todas las palabras con contenido) y no se guardaba.

  · lang_statement(texto) → (polaridad, idioma) | None   — solo órdenes sobre el idioma de la conversación, no gustos («me gusta el inglés»).
  · canonical(polaridad, idioma)                         — frase normalizada que se guarda.
  · has_negation(texto)                                  — para que decide_op no confunda una frase con su contraria.
  · consolidate_data(data)                               — limpia un perfil ya guardado (gritos, duplicados, órdenes de idioma en conflicto)."""
from __future__ import annotations

import re
import unicodedata

_LANGS = {
    "inglés": ("ingles", "english", "angles", "anglès", "inglés", "ingl"),
    "español": ("espanol", "español", "castellano", "spanish", "castella", "castellà", "espanyol"),
    "alemán": ("aleman", "alemán", "german", "deutsch", "alemany"),
    "catalán": ("catalan", "catalán", "catala", "català"),
    "francés": ("frances", "francés", "french", "francais", "français", "frances"),
    "chino": ("chino", "chinese", "xines", "xinès", "mandarin", "mandarín"),
}
_NEG = re.compile(
    r"\b(no|nunca|jamas|jamás|never|not|ni|sin|tampoco|don't|dont|doesn't|cannot|can't|prefiero\s+no|ya\s+no|no\s+quiero|no\s+hables|no\s+me\s+hables)\b",
    re.IGNORECASE)
_VERBO = re.compile(r"\b(hablar|hables|hablen|hable|habla|hablame|háblame|hablemos|responder|respondas|responde|respondeme|respóndeme|escribir|escribas|"
                    r"escribe|escribeme|escríbeme|contestar|contestes|talk|speak|reply|respond|answer|write|chat|conversar|"
                    r"talking|speaking|replying|answering|writing)\b", re.IGNORECASE)
_PREF = re.compile(r"\b(prefiero|prefiere|quiero|quiere|prefer|want|me\s+gustar[ií]a|would\s+like|necesito|need|usa|use|en\s+adelante|from\s+now)\b|"
                   r"\b(h[aá]blame|resp[oó]ndeme|escr[ií]beme|talk\s+to\s+me|reply\s+in|answer\s+in|respond\s+in|write\s+(?:to\s+me\s+)?in)\b", re.IGNORECASE)

# Orden en imperativo AL PRINCIPIO de la frase («Habla siempre en catalán», «Reply in French»). Solo al principio:
# «mi madre siempre habla en catalán» es un hecho sobre otra persona, no una orden.
_IMPERATIVO = re.compile(r"^\s*(?:por\s+favor[,\s]+|please[,\s]+)?(?:habla|h[aá]blame|responde|resp[oó]ndeme|contesta|escribe|escr[ií]beme|"
                         r"speak|reply|respond|answer|write)\b", re.IGNORECASE)


def _plain(t: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", (t or "").lower()) if unicodedata.category(c) != "Mn")


def _lang_in(texto: str) -> str | None:
    p = _plain(texto)
    for canon, alias in _LANGS.items():
        for a in alias:
            if re.search(r"\b" + re.escape(_plain(a)) + r"\w*", p):
                return canon
    return None


def has_negation(texto: str) -> bool:
    return bool(_NEG.search(_plain(texto)))


def lang_statement(texto: str) -> tuple[str, str] | None:
    """('pos'|'neg', idioma) si el texto es una ORDEN sobre el idioma en que hablar; None si no (p. ej. «me gusta el alemán»)."""
    t = texto or ""
    if not ((_PREF.search(t) or _IMPERATIVO.search(t)) and _VERBO.search(t)):
        return None
    lang = _lang_in(t)
    if not lang:
        return None
    # solo cuenta la negación de la frase entera; «prefiero que me hables en castellano» no tiene
    return ("neg" if has_negation(t) else "pos", lang)


def canonical(pol: str, lang: str) -> str:
    return f"Prefiere que le hablen en {lang}" if pol == "pos" else f"No quiere que le hablen en {lang}"


def es_gritado(t: str) -> bool:
    letras = [c for c in t if c.isalpha()]
    return len(letras) >= 4 and sum(c.isupper() for c in letras) / len(letras) >= 0.6


def consolidate_data(data: dict) -> bool:
    """Arregla `data` (perfil) in situ. Devuelve True si cambió algo."""
    facts = data.get("facts") or {}
    meta = data.setdefault("meta", {}) if "meta" in data or facts else {}
    cambio = False
    # 1) gritos y espacios
    for k, v in list(facts.items()):
        nuevo = " ".join(str(v).split())
        if es_gritado(nuevo):
            nuevo = nuevo.lower()
            nuevo = nuevo[:1].upper() + nuevo[1:]
        if nuevo != v:
            facts[k] = nuevo
            cambio = True
    # 2) duplicados exactos (ignorando mayúsculas y puntuación): se queda el más reciente
    vistos: dict[str, str] = {}
    for k in sorted(facts, key=lambda x: meta.get(x, 0)):
        n = re.sub(r"\W+", " ", facts[k].casefold()).strip()
        if n in vistos:
            facts.pop(vistos[n], None)
            meta.pop(vistos[n], None)
            cambio = True
        vistos[n] = k
    # 3) órdenes de idioma en conflicto: gana la más reciente
    ordenes = [(meta.get(k, 0), k) for k, v in facts.items() if lang_statement(v)]
    if len(ordenes) > 1:
        ordenes.sort()
        for _, k in ordenes[:-1]:
            facts.pop(k, None)
            meta.pop(k, None)
            cambio = True
    return cambio


def manual_sin_conflicto(manual: str, facts: dict, meta: dict, manual_ts: float = 0.0) -> str:
    """Quita del texto manual las órdenes de idioma si hay una más reciente en los datos (el texto guardado no se toca)."""
    if not manual:
        return manual
    recientes = [meta.get(k, 0) for k, v in facts.items() if lang_statement(v)]
    if not recientes or max(recientes) < manual_ts:
        return manual
    return "\n".join(ln for ln in manual.splitlines() if not lang_statement(ln)).strip()
