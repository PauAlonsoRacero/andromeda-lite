"""consistency_linter.py — lo que delata un trabajo sin acabar o hecho a trozos: textos de relleno (TODO, Lorem ipsum, XX %), un índice que no dice
lo que hay, referencias a apartados que no existen, monedas mezcladas. Sin modelo. `blocking` son los hallazgos con los que no se entrega."""
from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterator

_LETRA = r"A-Za-zÀ-ÿ0-9_"
PLACEHOLDER = re.compile(
    rf"(?<![{_LETRA}])(?:TODO|TBD|TBC|FIXME|XXX+|N/D pendiente|por definir|pendiente de (?:definir|completar|rellenar)|per definir|to be (?:defined|determined|confirmed|completed)|à définir|à compléter|wird ergänzt)(?![{_LETRA}])"
    rf"|lorem ipsum|dolor sit amet|(?<![{_LETRA}])X{{2,}}\s*(?:%|€|\$|£)|(?:€|\$|£)\s*X{{2,}}(?![{_LETRA}])|待定|待补充"
    r"|\[(?:insert\w*|inserir|nombre|nom|name|fecha|data|date|empresa|company|cargo|t[íi]tulo|title|tu |your |ihr |votre |votre|completar|rellenar|a[ñn]adir|add |xx+)[^\]\n]{0,60}\](?!\()"
    r"|<(?:insertar?|insert|nombre|name|fecha|date)[^>\n]{0,40}>", re.I)
_TODO_ES = re.compile(r"^(?:todo|todos|toda|todas)$", re.I)
_REF = re.compile(r"(?:apartad[oa]|secci[óo]n?|secció|section|abschnitt|cap[íi]tulo|cap[íi]tol|chapter|kapitel|chapitre)\s+(\d{1,2})(?![\d.,]*\s*%)", re.I)
_MONEDA = {"€": re.compile(r"€|\bEUR\b|\beuros?\b", re.I), "$": re.compile(r"\$\s?\d|\d\s?\$|\bUSD\b|\bd[óo]lares\b|\bdollars?\b", re.I), "£": re.compile(r"£|\bGBP\b"), "CHF": re.compile(r"\bCHF\b")}


def placeholders(t: str) -> list[str]:
    """Textos de relleno. «Todo» en minúsculas es una palabra normal en español: solo cuenta TODO en mayúsculas."""
    return [m.group(0) for m in PLACEHOLDER.finditer(str(t or "")) if not (_TODO_ES.match(m.group(0)) and m.group(0) != "TODO")]


def texts(kind: str, c: dict) -> Iterator[tuple[str, str]]:
    """(dónde, texto) de todo lo que la persona va a leer."""
    if kind == "slides":
        yield "title", str(c.get("title") or "")
        for i, s in enumerate(c.get("slides") or []):
            for k, v in s.items():
                if k not in ("layout", "id", "image", "image_ref", "icon"):
                    yield from ((f"slides/{i}", t) for t in _hojas(v))
    elif kind == "docs":
        yield "title", str(c.get("title") or "")
        for i, b in enumerate(c.get("blocks") or []):
            if b.get("type") != "code":
                yield from ((f"blocks/{i}", t) for k in ("text", "items", "header", "rows", "chart") for t in _hojas(b.get(k)))
    elif kind == "sheet":
        for i, s in enumerate(c.get("sheets") or [c]):
            yield from ((f"sheets/{i}", x) for r in s.get("rows") or [] for x in r if isinstance(x, str) and not x.startswith("="))
    elif kind == "design":
        for i, b in enumerate(c.get("artboards") or []):
            yield from ((f"artboards/{i}", str(ly["text"])) for ly in b.get("layers") or [] if ly.get("text"))
    elif kind == "whiteboard":
        yield from ((f"nodes/{i}", str(n.get("text") or "")) for i, n in enumerate(c.get("nodes") or []))
    elif kind == "data":
        yield from ((f"widgets/{i}", str(w.get("title") or "")) for i, w in enumerate(c.get("widgets") or []))
    elif kind == "page":
        yield "html", re.sub(r"(?is)<(script|style)\b.*?</\1>|<[^>]+>", " ", str(c.get("html") or ""))


def _hojas(v) -> Iterator[str]:
    if isinstance(v, str):
        yield v
    elif isinstance(v, dict):
        for x in v.values():
            yield from _hojas(x)
    elif isinstance(v, list):
        for x in v:
            yield from _hojas(x)


def _f(code: str, where: str, message: str, blocking: bool = False, **extra) -> dict:
    return {"code": code, "where": where, "message": message, "blocking": blocking, **extra}


def lint(kind: str, c: dict) -> list[dict]:
    out, todo = [], list(texts(kind, c))
    for donde, t in todo:
        for x in placeholders(t)[:3]:
            out.append(_f("placeholder", donde, f"queda un texto por rellenar: «{x}»", True, text=x))
    monedas = Counter(m for _, t in todo for m, r in _MONEDA.items() if r.search(t))
    if len(monedas) > 1 and (menos := monedas.most_common()[-1])[1] <= 2 < monedas.most_common()[0][1]:       # una suelta entre muchas: se ha colado
        donde = next(d for d, t in todo if _MONEDA[menos[0]].search(t))
        out.append(_f("currency", donde, f"aquí se usa {menos[0]} y en el resto {monedas.most_common()[0][0]}", text=menos[0]))
    if kind == "slides":
        tit = {_n(s.get("title")) for s in c.get("slides") or []}
        for i, s in enumerate(c.get("slides") or []):
            if s.get("layout") == "agenda" and (malos := [b for b in s.get("bullets") or [] if _n(b) not in tit]) and len(malos) > len(s["bullets"]) // 2:
                out.append(_f("agenda", f"slides/{i}", "el índice no coincide con los títulos de la presentación"))
    if kind == "docs":
        caps = sum(1 for b in c.get("blocks") or [] if b.get("type") == "heading" and int(b.get("level", 1)) == 1)
        for i, b in enumerate(c.get("blocks") or []):
            for m in _REF.finditer(str(b.get("text") or "")) if b.get("type") in ("paragraph", "callout") else ():
                if caps and int(m.group(1)) > caps:
                    out.append(_f("cross_reference", f"blocks/{i}", f"cita «{m.group(0)}» y solo hay {caps}", text=m.group(0)))
    return out


def _n(t) -> str:
    return re.sub(r"[\W_]+", " ", str(t or "")).strip().casefold()


def blocking(findings: list[dict]) -> list[dict]:
    return [f for f in findings if f["blocking"]]
