"""normalize.py — un dato de memoria siempre se guarda LIMPIO: sin MAYÚSCULAS GRITADAS, sin caracteres de control o raros, sin espacios
repetidos, con inicial en mayúscula y sin punto final suelto. Un único sitio (lo usan el perfil, el almacén semántico y las herramientas del
agente) para que lo guardado por patrones, por el modelo o por el usuario tenga la misma forma."""
from __future__ import annotations

import re
import unicodedata

MAX_CHARS = 600
_SIN_VALOR = re.compile(r"[\u200b-\u200f\u2028-\u202f\u2060-\u206f\ufeff\ufffd]")   # caracteres invisibles/de dirección, escritos como escapes (bandit B613)
_IDIOMA = re.compile(
    r"\b(prefiero|prefiere|quiero|i prefer|prefer(?:s)? to|háblame|hablame|respóndeme|respondeme|reply|respond|answer|talk to me)\b"
    r".{0,40}\b(hablar|hables|habla|responder|respondas|responde|talk|speak|reply|respond|answer|write|escribir)\b.{0,25}\b(en|in)\b\s+\w+",
    re.IGNORECASE)


def _quitar_raros(t: str) -> str:
    t = unicodedata.normalize("NFC", t)
    t = _SIN_VALOR.sub("", t)
    # fuera: control (Cc), formato (Cf), uso privado (Co), sustitutos (Cs) y símbolos gráficos/emoji (So); se conservan €, $, %, +, =…
    return "".join(ch for ch in t if (ch in "\n\t " or unicodedata.category(ch) not in ("Cc", "Cf", "Co", "Cs", "So", "Cn")))


def _desgritar(t: str) -> str:
    letras = [c for c in t if c.isalpha()]
    if len(letras) >= 4 and sum(c.isupper() for c in letras) / len(letras) >= 0.6:
        t = t.lower(); return t[:1].upper() + t[1:]
    return t


def clean_fact(texto: str, *, max_chars: int = MAX_CHARS, capitalize: bool = True) -> str:
    """Devuelve el dato normalizado ('' si no queda nada)."""
    t = _quitar_raros(str(texto or ""))
    t = " ".join(t.split())
    t = t.strip(" \t-–—•*·_`")
    t = _desgritar(t)
    if len(t) > max_chars:
        t = t[:max_chars].rsplit(" ", 1)[0].rstrip(",;: ")
    if not t:
        return ""
    if capitalize and t[0].isalpha():
        t = t[0].upper() + t[1:]
    t = t.rstrip(".") if t.endswith("..") is False and t.endswith(".") and t.count(".") == 1 and len(t) > 1 and not t[-2].isdigit() else t
    return t


def es_preferencia_de_idioma(texto: str) -> bool:
    """«Prefiero hablar en inglés», «I prefer to talk in English»: ocupa UNA ranura (la nueva sustituye a la anterior)."""
    return bool(_IDIOMA.search(texto or ""))


def _fmt(v, n: int = 160):
    if isinstance(v, (str, bytes)):
        s = v.decode("utf-8", "replace") if isinstance(v, bytes) else v
        return s if len(s) <= n else s[:n] + "…"
    if isinstance(v, (list, tuple, set)):
        return [_fmt(x, 80) for x in list(v)[:12]]
    if isinstance(v, dict):
        return {str(k): _fmt(x, 80) for k, x in list(v.items())[:12]}
    return v if isinstance(v, (int, float, bool, type(None))) else type(v).__name__


def trace_methods(cls, category: str, names: tuple[str, ...]) -> None:
    """Registra duración y errores. Los datos de memoria requieren registro de contenido explícito."""
    import asyncio
    import functools
    import time

    from app.observability import diagnostics as diag

    for name in names:
        fn = getattr(cls, name, None)
        if fn is None or getattr(fn, "__traced__", False):
            continue

        def make(fn=fn, name=name):
            def rep(args, kw, res, ms, exc=None):
                try:
                    if not diag.is_enabled():
                        return
                    detail = ""
                    if diag.accepts_private_detail():
                        data = {"args": [_fmt(a) for a in args], "kwargs": {k: _fmt(v) for k, v in kw.items()}}
                        if exc is None:
                            data["resultado"] = _fmt(res, 300)
                        detail = str(data)
                    diag.log(category, f"{cls.__name__}.{name}" + (f" FALLÓ: {type(exc).__name__}: {exc}" if exc else ""),
                             duration_ms=ms, level="error" if exc else "info", detail=detail, private=True)
                except Exception:                                 # noqa: BLE001
                    pass

            if asyncio.iscoroutinefunction(fn):
                @functools.wraps(fn)
                async def w(self, *a, **kw):
                    t0 = time.perf_counter()
                    try:
                        r = await fn(self, *a, **kw)
                    except Exception as exc:                      # noqa: BLE001
                        rep(a, kw, None, (time.perf_counter() - t0) * 1000, exc)
                        raise
                    rep(a, kw, r, (time.perf_counter() - t0) * 1000)
                    return r
            else:
                @functools.wraps(fn)
                def w(self, *a, **kw):
                    t0 = time.perf_counter()
                    try:
                        r = fn(self, *a, **kw)
                    except Exception as exc:                      # noqa: BLE001
                        rep(a, kw, None, (time.perf_counter() - t0) * 1000, exc)
                        raise
                    rep(a, kw, r, (time.perf_counter() - t0) * 1000)
                    return r
            w.__traced__ = True
            return w
        setattr(cls, name, make())
