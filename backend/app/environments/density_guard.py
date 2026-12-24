"""density_guard.py — cuánto cabe en cada vista. Lo que sobra no se borra: pasa a las notas del orador o a otra diapositiva, y un párrafo largo se
parte por donde acaba una frase. Trabaja sobre el contenido (diccionarios), sin modelo: el mismo texto sale siempre igual."""
from __future__ import annotations

import copy
import re

MAX_WORDS = 60                                           # palabras a la vista en una diapositiva
MAX_PARAGRAPH = 75                                       # unas cinco líneas de un A4 a 10,5 puntos
MAX_COLS = 6
MAX_ROWS = 8
_NEXO = {"y", "e", "o", "u", "i", "para", "porque", "mientras", "aunque", "and", "or", "so", "because", "while", "und", "oder", "damit", "et", "ou", "pour", "perquè", "per"}      # donde se puede parar
_FRASE = re.compile(r"(?<=[.!?…。！？])\s+(?=[\"«“(¿¡A-ZÁÉÍÓÚÀÈÒÜÑÇÄÖ\d])|(?<=[。！？])")


def count(*textos) -> int:
    """Palabras de verdad; en chino, dos caracteres cuentan como una."""
    t = " ".join(str(x) for x in textos if x)
    cjk = len(re.findall(r"[\u4e00-\u9fff]", t))
    return len(re.findall(r"[^\W_]+(?:[.,'’-][^\W_]+)*", re.sub(r"[\u4e00-\u9fff]", " ", t))) + cjk // 2


def visible(s: dict) -> int:
    """Palabras que se ven en una diapositiva. Las tablas no cuentan: su límite son filas y columnas."""
    return count(s.get("title"), s.get("subtitle"), s.get("quote"), s.get("left_title"), s.get("right_title"), *(s.get("bullets") or []), *(s.get("left") or []), *(s.get("right") or []),
                 *(x for c in s.get("cards") or [] for x in (c.get("title"), c.get("text"))), *(x for c in s.get("steps") or [] for x in (c.get("when"), c.get("title"), c.get("text"))),
                 *(x for c in s.get("kpis") or [] for x in (c.get("value"), c.get("label"), c.get("delta"))))


def _corta(t: str, n: int) -> str:
    """Hasta `n` palabras, siempre donde la frase puede acabar. Si no hay dónde, se queda entera: mejor letra algo menor que media frase con puntos suspensivos."""
    ps = t.split()
    if len(ps) <= n:
        return t
    for k in range(n, max(2, n // 2), -1):
        if ps[k - 1][-1] in ".;:!?,":
            return " ".join(ps[:k]).rstrip(",;:") + ("" if ps[k - 1][-1] in ".!?" else ".")
    for k in range(n, max(3, n // 2), -1):
        if ps[k].lower() in _NEXO:
            return " ".join(ps[:k]).rstrip(",;:")
    return t


def _a_notas(s: dict, texto: str) -> None:
    notas = str(s.get("notes") or "")
    if texto and texto not in notas:
        s["notes"] = (notas + ("\n" if notas else "") + texto)[:2000]


def fit_slide(s: dict, limit: int = MAX_WORDS) -> dict:
    """La misma diapositiva dentro del límite: acorta los textos más largos y guarda la versión completa en las notas."""
    if visible(s) <= limit:
        return s
    s = copy.deepcopy(s)
    listas = [k for k in ("bullets", "left", "right") if s.get(k)]
    fichas = [(k, "text") for k in ("cards", "steps") if s.get(k)]
    for tope in (16, 13, 10, 8, 6):
        for k in listas:
            for i, t in enumerate(s[k]):
                if (c := _corta(t, tope)) != t:
                    _a_notas(s, t)
                    s[k][i] = c
        for k, campo in fichas:
            for q in s[k]:
                if q.get(campo) and (c := _corta(q[campo], tope)) != q[campo]:
                    _a_notas(s, f"{q['title']}: {q[campo]}")
                    q[campo] = c
        if visible(s) <= limit:
            return s
    if s.get("subtitle"):
        _a_notas(s, s["subtitle"])
        s["subtitle"] = _corta(s["subtitle"], 12)
    if s.get("quote") and visible(s) > limit:
        _a_notas(s, s["quote"])
        s["quote"] = _corta(s["quote"], limit - 12)
    return s


def split_slide(s: dict, limit: int = MAX_WORDS) -> list[dict]:
    """Dos diapositivas cuando partir es mejor que recortar: listas y tarjetas largas, y tablas con demasiadas filas. El título lleva (1/2) y (2/2)."""
    def dos(a: dict, b: dict) -> list[dict]:
        for i, x in enumerate((a, b), 1):
            x["title"] = f"{s['title'][:112]} ({i}/2)"
        b.pop("id", None)
        b.pop("notes", None)
        return [a, b]
    filas = (s.get("table") or {}).get("rows") or []
    if s.get("layout") == "table" and len(filas) > MAX_ROWS:
        m = (len(filas) + 1) // 2
        a, b = copy.deepcopy(s), copy.deepcopy(s)
        a["table"]["rows"], b["table"]["rows"] = filas[:m], filas[m:]
        return dos(a, b)
    if visible(s) <= limit * 1.35:                       # se pasa por poco: basta con acortar
        return [s]
    for k, minimo in (("bullets", 4), ("cards", 5)):
        xs = s.get(k) or []
        if s.get("layout") == k and len(xs) >= minimo:
            m = (len(xs) + 1) // 2
            a, b = copy.deepcopy(s), copy.deepcopy(s)
            a[k], b[k] = xs[:m], xs[m:]
            return dos(a, b)
    return [s]


def slides(xs: list[dict], *, split: bool = True, fit: bool = True, limit: int = MAX_WORDS, cap: int = 60) -> list[dict]:
    """Toda la presentación dentro del límite. Con `split`, lo muy cargado se reparte en dos vistas; sin él (número pedido), solo se acorta."""
    out: list[dict] = []
    for i, s in enumerate(xs):
        partes = split_slide(s, limit) if split and len(out) + len(xs) - i < cap else [s]
        out += [fit_slide(p, limit) for p in partes] if fit else partes
    return out


def paragraph(t: str, limit: int = MAX_PARAGRAPH) -> list[str]:
    """Un párrafo largo, en varios de tamaño parecido y siempre entre frases."""
    if count(t) <= limit * 1.2:
        return [t]
    fs = _FRASE.split(t)
    if len(fs) < 2:
        return [t]
    n = max(2, -(-count(t) // limit))
    meta, out, act = count(t) / n, [], []
    for f in fs:
        act.append(f)
        if count(" ".join(act)) >= meta * 0.85 and len(out) < n - 1:
            out.append(" ".join(act))
            act = []
    if act:
        if out and count(" ".join(act)) < 12:
            out[-1] += " " + " ".join(act)
        else:
            out.append(" ".join(act))
    return out


def blocks(bs: list[dict]) -> list[dict]:
    """Bloques de un documento: párrafos de cinco líneas como mucho y tablas de seis columnas (las que sobran van en otra tabla, con la primera repetida)."""
    out: list[dict] = []
    for b in bs:
        if b.get("type") == "paragraph":
            trozos = paragraph(str(b.get("text") or ""))
            out += [{**b, "text": t} if i == 0 else {k: v for k, v in b.items() if k != "id"} | {"text": t} for i, t in enumerate(trozos)]
        elif b.get("type") == "table" and max([len(b.get("header") or []), *(len(r) for r in b.get("rows") or [])], default=0) > MAX_COLS:
            n = max(len(b.get("header") or []), *(len(r) for r in b["rows"]))
            for i, a in enumerate(range(1, n, MAX_COLS - 1)):
                corta = lambda r, a=a: [*r[:1], *r[a:a + MAX_COLS - 1]]      # noqa: E731
                out.append({**({k: v for k, v in b.items() if k != "id"} if i else b), **({"header": corta(b["header"])} if b.get("header") else {}), "rows": [corta(r) for r in b["rows"]]})
        else:
            out.append(b)
    return out
