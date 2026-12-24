"""language.py — español o inglés a partir del texto, sin dependencias. Lo usan el medidor de contexto y la revisión de lo escrito."""
from __future__ import annotations

import re

_ES_HINT = re.compile(r"[áéíóúñ¿¡]|\b(el|la|los|las|que|de|un|una|por|para|con|es|en)\b", re.I)
_LANG_CACHE: dict[str, str] = {}
_LANG_CACHE_MAX_LEN = 4000              # solo se memorizan textos cortos (mensajes): un prompt enorme no se queda retenido
_LANG_CACHE_MAX = 4096


def _detect_lang(text: str) -> str:
    hits = len(_ES_HINT.findall(text or ""))
    return "es" if hits >= max(2, len(text or "") // 80) else "en"


def detect_lang(text: str) -> str:
    """PERF-ARCH: memoizada por texto. Cada turno re-estima todo el historial (`ContextMeter.estimate` por mensaje): en 15 turnos eran
    ~4 800 pasadas de la expresión regular sobre los MISMOS mensajes. Resultado idéntico al cálculo directo."""
    if not text or len(text) > _LANG_CACHE_MAX_LEN:
        return _detect_lang(text)
    r = _LANG_CACHE.get(text)
    if r is None:
        if len(_LANG_CACHE) >= _LANG_CACHE_MAX:
            _LANG_CACHE.clear()                         # vaciado simple: acotado y sin bloqueos (dict.get/set son atómicos)
        r = _LANG_CACHE[text] = _detect_lang(text)
    return r
