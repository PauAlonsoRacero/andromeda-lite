"""language.py — español o inglés a partir del texto, sin dependencias. Lo usan el medidor de contexto y la revisión de lo escrito."""
from __future__ import annotations

import re

_ES_HINT = re.compile(r"[áéíóúñ¿¡]|\b(el|la|los|las|que|de|un|una|por|para|con|es|en)\b", re.I)
_LANG_CACHE: dict[str | tuple[int, int], str] = {}
_LANG_CACHE_MAX_LEN = 4000              # a partir de aquí se memoriza por longitud y huella: un prompt enorme no se queda retenido
_LANG_CACHE_MAX = 4096


def _detect_lang(text: str) -> str:
    hits = len(_ES_HINT.findall(text or ""))
    return "es" if hits >= max(2, len(text or "") // 80) else "en"


def detect_lang(text: str) -> str:
    """PERF-ARCH: memoizada por texto. Cada turno re-estima todo el historial (`ContextMeter.estimate` por mensaje): en 15 turnos eran
    ~4 800 pasadas de la expresión regular sobre los MISMOS mensajes. Los resultados de
    herramientas (8.000-20.000 caracteres) son lo más caro de medir y también se repiten en cada paso."""
    if not text:
        return _detect_lang(text)
    key = text if len(text) <= _LANG_CACHE_MAX_LEN else (len(text), hash(text))      # Python guarda la huella en la propia cadena
    r = _LANG_CACHE.get(key)
    if r is None:
        if len(_LANG_CACHE) >= _LANG_CACHE_MAX:
            _LANG_CACHE.clear()                         # vaciado simple: acotado y sin bloqueos (dict.get/set son atómicos)
        r = _LANG_CACHE[key] = _detect_lang(text)
    return r
