"""citations.py — citas con verificación mecánica (Fase 5.2). Sin LLM.

Las fuentes recuperadas tienen id estable [1..n]; el modelo cita [n]. Aquí se comprueba, de forma determinista:
  · cada [n] existe (si no, se quita y se marca «cita inexistente»);
  · frase con cifra/fecha/nombre propio y SIN cita → «sin fuente»;
  · solape léxico frase↔fragmento citado por debajo del umbral → «cita débil» (umbral configurable; se reportan falsos positivos);
  · URL escrita por el modelo que no se consultó → «URL no consultada» (se neutraliza: nunca llega como enlace verificado).
Solo lo que consta en la procedencia se marca «verificada». El texto de las fuentes es DATO, nunca instrucción.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

DEFAULT_THRESHOLD = 0.18          # fracción de términos con contenido de la frase presentes en el fragmento; SIN calibrar con modelos reales
_CITE = re.compile(r"\[(\d{1,3})\]")
_URL = re.compile(r"https?://[^\s<>\")\]]+", re.I)
_SENT = re.compile(r"(?<=[.!?…])\s+(?=[A-ZÁÉÍÓÚÑÜ¿¡\[\"“0-9])|\n+")
_NUM = re.compile(r"\d")
_STOP = frozenset("""el la los las un una unos unas de del al a en y o u e que se su sus por para con sin sobre entre como más menos muy ya no si es son fue
fueron ser está están hay ha han lo le les me te nos este esta estos estas ese esa eso aquel the a an of and or to in on for with by is are was were be
has have had it its this that these those as at from not también pero aunque cuando donde porque mientras según hasta desde tras ante bajo""".split())


def _norm(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s.lower()) if unicodedata.category(c) != "Mn")


def _terms(s: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]{3,}", _norm(s)) if w not in _STOP}


@dataclass
class Source:
    id: int
    url: str = ""
    title: str = ""
    text: str = ""            # fragmento recuperado


@dataclass
class Flag:
    kind: str                 # inexistente | sin_fuente | debil | url_no_consultada
    sentence: str
    cite: int | None = None
    detail: str = ""


@dataclass
class CheckResult:
    text: str
    flags: list[Flag] = field(default_factory=list)
    verified: list[int] = field(default_factory=list)       # ids citados y bien respaldados
    verified_urls: list[str] = field(default_factory=list)

    def by_kind(self, k: str) -> list[Flag]:
        return [f for f in self.flags if f.kind == k]


def _needs_source(sentence: str) -> bool:
    """Cifra, fecha o nombre propio (palabra capitalizada que no abre la frase)."""
    s = sentence.replace("⟦URL no consultada⟧", " ").strip()
    if _NUM.search(_CITE.sub("", _URL.sub("", s))):
        return True
    palabras = re.findall(r"[A-Za-zÁÉÍÓÚÑÜáéíóúñü][\wÁÉÍÓÚÑÜáéíóúñü]+", s)
    return any(w[0].isupper() and len(w) > 2 and w.lower() not in _STOP for w in palabras[1:])


def check(answer: str, sources: list[Source], consulted_urls: set[str] | frozenset[str] = frozenset(), *,
          threshold: float = DEFAULT_THRESHOLD) -> CheckResult:
    by_id = {s.id: s for s in sources}
    consulted = {u.rstrip("/").lower() for u in consulted_urls} | {s.url.rstrip("/").lower() for s in sources if s.url}
    flags: list[Flag] = []
    good: list[int] = []
    out_parts: list[str] = []
    for raw in [p for p in re.split(r"(\n\s*\n)", answer or "")]:
        if not raw.strip():
            out_parts.append(raw)
            continue
        sents = _SENT.split(raw)
        new: list[str] = []
        for sent in sents:
            if not sent or not sent.strip():
                new.append(sent)
                continue
            ids = [int(x) for x in _CITE.findall(sent)]
            # 1) citas inexistentes
            for n in {i for i in ids if i not in by_id}:
                flags.append(Flag("inexistente", sent.strip(), n, f"[{n}] no es ninguna fuente recuperada"))
                sent = re.sub(rf"\s?\[{n}\]", "", sent)
            ids = [i for i in ids if i in by_id]
            # 2) URL no consultada
            for u in _URL.findall(sent):
                clean = u.rstrip(".,;:)")
                if clean.rstrip("/").lower() not in consulted:
                    flags.append(Flag("url_no_consultada", sent.strip(), None, clean))
                    sent = sent.replace(u, "⟦URL no consultada⟧")
            body = _CITE.sub("", sent)
            # 3) sin fuente / cita débil
            if not ids:
                if _needs_source(body):
                    flags.append(Flag("sin_fuente", sent.strip()))
            else:
                t = _terms(body)
                for i in ids:
                    st = _terms(by_id[i].text + " " + by_id[i].title)
                    ratio = (len(t & st) / len(t)) if t else 1.0
                    if t and ratio < threshold:
                        flags.append(Flag("debil", sent.strip(), i, f"solape {ratio:.2f} < {threshold:.2f}"))
                    elif i not in good:
                        good.append(i)
            new.append(sent)
        out_parts.append(" ".join(x for x in new if x is not None) if len(sents) > 1 and "\n" not in raw else "".join(new) if "\n" in raw else " ".join(new))
    verified_urls = [by_id[i].url for i in good if by_id[i].url]
    return CheckResult("".join(out_parts), flags, good, verified_urls)


def render_sources(sources: list[Source], used: list[int] | None = None) -> str:
    """Lista de fuentes con el mismo id que en el texto: un solo camino a las fuentes."""
    rows = [s for s in sources if used is None or s.id in used]
    return "\n".join(f"[{s.id}] {s.title or s.url} — {s.url}" for s in rows)
